"""CLI tests with real databases and files, independent of the plant."""

import asyncio
import fcntl
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import aiomqtt
import pytest
from sqlalchemy import create_engine, make_url

from tests.test_external_zigbee import _broker
from thermoctl.cli import main
from thermoctl.config import get_settings
from thermoctl.db.datenpunkt_db import (
    DatenpunktFehler,
    _mariadb_config,
    mariadb_database,
    mariadb_transfer,
    sqlite_path,
    sqlite_valid,
)
from thermoctl.db.engine import create_engine_from_settings
from thermoctl.db.migration_lock import migration_lock
from thermoctl.db.schema_state import SchemaMismatch, check_schema, migration_head

# Contract with migrations/env.py and the startup check, named here on purpose.
RESTORE_MARKER = "datenpunkt_wiederherstellung_offen"


@pytest.fixture
def gateway(tmp_path, monkeypatch, capsys):
    db = tmp_path / "live.db"
    store = tmp_path / "datenpunkte"
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", f"sqlite:///{db}")
    get_settings.cache_clear()

    def unexpected_server(*args, **kwargs):
        pytest.fail("Datenpunkt-Kommandos dürfen den Webserver nicht starten")

    monkeypatch.setattr("thermoctl.cli.uvicorn.run", unexpected_server)

    def cli(*args):
        monkeypatch.setattr(sys, "argv", ["thermoctl", "datenpunkt", "--ablage", str(store), *args])
        main()
        return json.loads(capsys.readouterr().out)

    yield db, store, cli
    get_settings.cache_clear()


def read_rows(db):
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute("SELECT id FROM measurements ORDER BY id").fetchall()


def test_online_copy_with_active_wal_writer_and_retention(gateway):
    db, store, cli = gateway
    with closing(sqlite3.connect(db)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY)")
        points = []
        for value in range(1, 4):
            writer.execute("INSERT INTO measurements VALUES (?)", (value,))
            writer.commit()
            writer.execute("INSERT INTO measurements VALUES (99)")
            assert Path(f"{db}-wal").stat().st_size > 0
            point = cli("erstellen")
            points.append(point["datenpunkt"])
            backup = store / points[-1] / "thermoctl.sqlite"
            assert read_rows(backup) == [(i,) for i in range(1, value + 1)]
            with closing(sqlite3.connect(backup)) as copy:
                assert copy.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            writer.rollback()
    assert sorted(p.name for p in store.iterdir() if p.is_dir()) == points[-2:]


def test_restore_only_on_failure_and_radio_only_on_corruption(gateway, tmp_path):
    db, store, cli = gateway
    z2m = tmp_path / "z2m"
    matter = tmp_path / "matter"
    z2m.mkdir()
    matter.mkdir()
    paths = ("--z2m", str(z2m), "--matter", str(matter))
    z2m_file = z2m / "database.db"
    z2m_file.write_text("Zigbee vor dem Update")
    (z2m / "log").mkdir()
    (z2m / "log" / "test.log").touch()
    matter_file = matter / "instance.json"
    matter_file.write_text("Matter vor dem Update")
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO measurements VALUES (1)")
    with pytest.raises(SystemExit, match="1"):
        cli("erstellen", *paths)
    cli("kopplung", "sperren")
    point = cli("erstellen", *paths, "--funkspeicher-gestoppt")["datenpunkt"]
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO measurements VALUES (2)")
    z2m_file.write_text("Zigbee nach dem Update")
    matter_file.write_text("Matter nach dem Update")
    restore = ("wiederherstellen", point, *paths)
    assert cli(*restore, "--grund", "rollback")["wiederhergestellt"] == []
    assert read_rows(db) == [(1,), (2,)]
    with pytest.raises(SystemExit, match="1"):
        cli(*restore, "--grund", "migration-fehlgeschlagen")
    result = cli(*restore, "--grund", "migration-fehlgeschlagen", "--dienste-gestoppt")
    assert result["wiederhergestellt"] == ["db"]
    assert result["verlustminuten"] >= 0
    assert read_rows(db) == [(1,)]
    assert z2m_file.read_text() == "Zigbee nach dem Update"
    assert matter_file.read_text() == "Matter nach dem Update"
    result = cli(*restore, "--grund", "rollback", "--beschaedigt", "matter", "--dienste-gestoppt")
    assert result["wiederhergestellt"] == ["matter"]
    assert z2m_file.read_text() == "Zigbee nach dem Update"
    assert matter_file.read_text() == "Matter vor dem Update"
    result = cli(*restore, "--grund", "rollback", "--beschaedigt", "z2m", "--dienste-gestoppt")
    assert result["wiederhergestellt"] == ["z2m"]
    assert z2m_file.read_text() == "Zigbee vor dem Update"
    assert not (z2m / "log").exists()
    with pytest.raises(SystemExit, match="1"):
        cli(*restore, "--grund", "db-beschaedigt", "--dienste-gestoppt")
    assert read_rows(db) == [(1,)]
    db.write_bytes(b"defekte Datenbank")
    Path(f"{db}-wal").write_bytes(b"unbrauchbares WAL")
    Path(f"{db}-shm").write_bytes(b"unbrauchbarer Index")
    repair = cli(*restore, "--grund", "db-beschaedigt", "--dienste-gestoppt")
    assert repair["wiederhergestellt"] == ["db"]
    assert not Path(f"{db}-wal").exists()
    assert not Path(f"{db}-shm").exists()
    assert read_rows(db) == [(1,)]

    backup = store / point / "thermoctl.sqlite"
    backup.write_bytes(b"defekte Sicherung")
    with pytest.raises(SystemExit, match="1"):
        cli(*restore, "--grund", "migration-fehlgeschlagen", "--dienste-gestoppt")
    assert read_rows(db) == [(1,)]


def test_pairing_switch_survives_cli_invocations(gateway):
    _, _, cli = gateway
    assert cli("kopplung", "status") == {"gesperrt": False}
    assert cli("kopplung", "sperren") == {"gesperrt": True}
    assert cli("kopplung", "status") == {"gesperrt": True}
    assert cli("kopplung", "freigeben") == {"gesperrt": False}
    assert cli("kopplung", "status") == {"gesperrt": False}


def test_mariadb_dump_and_restore_removes_tables_from_failed_migration(
    gateway, monkeypatch, settings, capsys
):
    test_url = os.environ.get("THERMOCTL_DATENPUNKT_TEST_MARIADB_URL", settings.database_url)
    url = make_url(test_url)
    if url.get_backend_name() == "sqlite":
        pytest.skip("MariaDB-Test-URL fehlt")
    _, _, cli = gateway
    schema = f"thermoctl_datenpunkt_{uuid4().hex[:12]}"
    admin = create_engine(url._replace(database=None))
    with admin.begin() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE `{schema}`")
    engine = create_engine(url.set(database=schema))
    monkeypatch.setenv(
        "THERMOCTL_DATABASE_URL", url.set(database=schema).render_as_string(hide_password=False),
    )
    try:
        monkeypatch.setenv("THERMOCTL_MIGRATION_LOCK_TIMEOUT_SECONDS", "1")
        with engine.connect() as migration, migration_lock(migration, str(url)):
            with pytest.raises(SystemExit, match="1"):
                cli("erstellen")
        assert "Konnte die Migrationssperre" in capsys.readouterr().err

        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE measurements (id INT PRIMARY KEY)")
            conn.exec_driver_sql("INSERT INTO measurements VALUES (1)")
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE unsafe (id INT) ENGINE=MyISAM")
        with pytest.raises(SystemExit, match="1"):
            cli("erstellen")
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP TABLE unsafe")
        with engine.begin() as writer:
            writer.exec_driver_sql("INSERT INTO measurements VALUES (2)")
            point = cli("erstellen")["datenpunkt"]
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE migration_partial (id INT PRIMARY KEY)")
        cli("wiederherstellen", point, "--grund", "rollback")
        with engine.connect() as conn:
            rows = conn.exec_driver_sql("SELECT id FROM measurements ORDER BY id").all()
            assert rows == [(1,), (2,)]
        cli("wiederherstellen", point, "--grund", "migration-fehlgeschlagen", "--dienste-gestoppt")
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT id FROM measurements ORDER BY id").all() == [(1,)]
            assert conn.exec_driver_sql("SHOW TABLES").scalars().all() == ["measurements"]
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.exec_driver_sql(f"DROP DATABASE `{schema}`")
        admin.dispose()


@pytest.mark.migration
def test_sqlite_failed_batch_migration_rolls_back_ddl(tmp_path):
    root = tmp_path / "migrations"
    versions = root / "versions"
    versions.mkdir(parents=True)
    shutil.copyfile("migrations/env.py", root / "env.py")
    cfg = tmp_path / "alembic.ini"
    ini = Path("alembic.ini").read_text()
    cfg.write_text(ini.replace("script_location = migrations", f"script_location = {root}"))
    (versions / "first.py").write_text("""
import sqlalchemy as sa
from alembic import op
revision, down_revision = 'first', None
def upgrade():
    op.create_table('t', sa.Column('id', sa.Integer, primary_key=True))
    op.execute('INSERT INTO t (id) VALUES (1)')
""")
    (versions / "second.py").write_text("""
import sqlalchemy as sa
from alembic import op
revision, down_revision = 'second', 'first'
def upgrade():
    with op.batch_alter_table('t', recreate='always') as batch:
        batch.add_column(sa.Column('extra', sa.Integer))
    raise RuntimeError('simulierter Migrationsfehler')
""")
    db = tmp_path / "migration.db"
    env = {**os.environ, "THERMOCTL_DATABASE_URL": f"sqlite:///{db}"}
    command = [sys.executable, "-m", "alembic", "-c", str(cfg), "upgrade"]
    first = subprocess.run(  # noqa: S603 - local interpreter and fixed Alembic command
        [*command, "first"], env=env, capture_output=True, text=True, check=False,
    )
    assert first.returncode == 0, first.stderr
    second = subprocess.run(  # noqa: S603 - local interpreter and fixed Alembic command
        [*command, "head"], env=env, capture_output=True, text=True, check=False,
    )
    assert second.returncode != 0
    assert "simulierter Migrationsfehler" in second.stderr
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT * FROM t").fetchall() == [(1,)]
        assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [("first",)]
        leftovers = conn.execute("SELECT name FROM sqlite_master WHERE name LIKE '_alembic_tmp%'")
        assert leftovers.fetchall() == []


@pytest.mark.anyio
async def test_pairing_switch_closes_real_mqtt_window_and_rejects_reopening(
    gateway, monkeypatch, tmp_path,
):
    _, _, cli = gateway
    z2m = tmp_path / "z2m"
    z2m.mkdir()
    async with _broker() as port:
        monkeypatch.setenv("THERMOCTL_MQTT_HOST", "127.0.0.1")
        monkeypatch.setenv("THERMOCTL_MQTT_PORT", str(port))
        monkeypatch.setenv("THERMOCTL_MQTT_USERNAME", "zigbee-test")
        monkeypatch.setenv("THERMOCTL_MQTT_PASSWORD", "test-only")
        monkeypatch.setenv("THERMOCTL_MQTT_BASE_TOPIC", "lab/z2m")
        requests = []
        reject = False

        async def coordinator(client):
            async for message in client.messages:
                request = json.loads(message.payload)
                requests.append(request["time"])
                response = "lab/z2m/bridge/response/permit_join"
                await client.publish(response, "kein JSON")
                await client.publish(response, '{"status":"ok","transaction":"fremd"}')
                await client.publish(response, json.dumps({
                    "data": {"time": request["time"]},
                    "status": "error" if reject else "ok",
                    "transaction": request["transaction"],
                }))

        async with aiomqtt.Client(
            "127.0.0.1", port, username="zigbee-test", password="test-only",
        ) as client:
            await client.subscribe("lab/z2m/bridge/request/permit_join")
            task = asyncio.create_task(coordinator(client))
            try:
                assert await asyncio.to_thread(cli, "kopplung", "oeffnen", "--sekunden", "10") == {
                    "gesperrt": False,
                }
                assert await asyncio.to_thread(cli, "kopplung", "sperren") == {"gesperrt": True}
                with pytest.raises(SystemExit, match="1"):
                    await asyncio.to_thread(cli, "kopplung", "oeffnen")
                await asyncio.to_thread(cli, "kopplung", "freigeben")
                reject = True
                with pytest.raises(SystemExit, match="1"):
                    await asyncio.to_thread(cli, "kopplung", "sperren")
                with pytest.raises(SystemExit, match="1"):
                    await asyncio.to_thread(
                        cli, "erstellen", "--z2m", str(z2m), "--funkspeicher-gestoppt",
                    )
                assert requests == [10, 0, 0]
            finally:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task


def test_failed_backup_does_not_rotate_the_last_two_points(gateway, capsys):
    db, store, cli = gateway
    with closing(sqlite3.connect(db)) as writer, writer:
        writer.execute("CREATE TABLE measurements (id INTEGER CHECK (id > 0))")
        writer.execute("INSERT INTO measurements VALUES (1)")
    points = [cli("erstellen")["datenpunkt"] for _ in range(2)]
    with closing(sqlite3.connect(db)) as writer, writer:
        writer.execute("PRAGMA ignore_check_constraints=ON")
        writer.execute("INSERT INTO measurements VALUES (-1)")
    with pytest.raises(SystemExit, match="1"):
        cli("erstellen")
    assert "integrity_check" in capsys.readouterr().err
    assert sorted(p.name for p in store.iterdir() if p.is_dir()) == points


def test_private_storage_serializes_gateway_commands(gateway, capsys):
    _, store, cli = gateway
    store.mkdir(mode=0o755)
    with pytest.raises(SystemExit, match="1"):
        cli("kopplung", "status")
    assert "0700" in capsys.readouterr().err
    store.chmod(0o700)
    with (store / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SystemExit, match="1"):
            cli("kopplung", "sperren")
        assert "läuft bereits" in capsys.readouterr().err
    assert cli("kopplung", "status") == {"gesperrt": False}


def test_restore_validates_requested_paths_and_manifest(gateway, tmp_path, capsys):
    db, store, cli = gateway
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY)")
    point = cli("erstellen")["datenpunkt"]
    restore = ("wiederherstellen", point, "--grund", "rollback", "--dienste-gestoppt")
    with pytest.raises(SystemExit, match="1"):
        cli(*restore, "--beschaedigt", "matter")
    assert "Zielpfad" in capsys.readouterr().err
    with pytest.raises(SystemExit, match="1"):
        cli(*restore, "--beschaedigt", "matter", "--matter", str(store / "falsch"))
    assert "getrennt" in capsys.readouterr().err
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "echtes-ziel")
    with pytest.raises(SystemExit, match="1"):
        cli(*restore, "--beschaedigt", "matter", "--matter", str(link))
    assert "Symlinks" in capsys.readouterr().err
    with pytest.raises(SystemExit, match="1"):
        cli(*restore, "--beschaedigt", "matter", "--matter", str(tmp_path / "matter"))
    assert "fehlt oder ist beschädigt" in capsys.readouterr().err
    options = ("--grund", "migration-fehlgeschlagen", "--dienste-gestoppt")
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", "../andere-sicherung", *options)
    assert "Datenpunkt-Kennung" in capsys.readouterr().err
    manifest = store / point / "manifest.json"
    manifest.write_text('{"version":2}')
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *options)
    assert "passt nicht" in capsys.readouterr().err
    manifest.unlink()
    manifest.symlink_to(db)
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *options)
    assert "Ungültiger Datenpunkt" in capsys.readouterr().err


def test_radio_backup_rejects_missing_stores_and_links(gateway, tmp_path, capsys):
    db, store, cli = gateway
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY)")
    matter = tmp_path / "matter"
    args = ("erstellen", "--matter", str(matter), "--funkspeicher-gestoppt")
    with pytest.raises(SystemExit, match="1"):
        cli(*args)
    assert "Funkspeicher matter fehlt" in capsys.readouterr().err
    matter.mkdir()
    (matter / "link").symlink_to(db)
    with pytest.raises(SystemExit, match="1"):
        cli(*args)
    assert "keine reguläre Datei" in capsys.readouterr().err
    (matter / "link").unlink()
    point = cli(*args)["datenpunkt"]
    (store / point / "matter" / "link").symlink_to(db)
    with pytest.raises(SystemExit, match="1"):
        cli(
            "wiederherstellen", point, "--grund", "rollback", "--beschaedigt", "matter",
            "--matter", str(matter), "--dienste-gestoppt",
        )
    assert "nur reguläre Dateien" in capsys.readouterr().err


def test_missing_sqlite_file_is_an_error_and_is_not_created(gateway, capsys):
    db, _, cli = gateway
    with pytest.raises(SystemExit, match="1"):
        cli("erstellen")
    assert "Datenpunkt fehlgeschlagen (OperationalError)" in capsys.readouterr().err
    assert not db.exists()
    with pytest.raises(sqlite3.OperationalError):
        sqlite_valid(db)


@pytest.mark.parametrize("url", ("sqlite://", "sqlite:///:memory:", "sqlite:///file.db?uri=true"))
def test_only_regular_sqlite_databases_are_supported(url):
    with pytest.raises(DatenpunktFehler, match="Dateibasierte SQLite"):
        sqlite_path(make_url(url))


def test_mariadb_client_config_is_scoped_and_fails_closed():
    with pytest.raises(DatenpunktFehler, match="mit PyMySQL"):
        mariadb_database(make_url("postgresql:///app"))
    with pytest.raises(DatenpunktFehler, match="eigenes MariaDB"):
        mariadb_database(make_url("mysql+pymysql:///mysql"))
    with pytest.raises(DatenpunktFehler, match="nicht unterstützt"):
        _mariadb_config(make_url("mysql+pymysql:///app?unknown=1"))
    with pytest.raises(DatenpunktFehler, match="ssl_ca"):
        _mariadb_config(make_url("mysql+pymysql:///app?ssl_cert=cert.pem"))
    opts = _mariadb_config(make_url("mysql+pymysql:///app?ssl_ca=ca.pem&charset=utf8mb4"))
    assert 'ssl-ca="ca.pem"' in opts
    assert 'default-character-set="utf8mb4"' in opts
    assert "ssl-verify-server-cert" in opts


def test_mariadb_client_failures_report_no_connection_secrets(tmp_path, monkeypatch):
    url = make_url("mysql+pymysql://user:example-secret@127.0.0.1/app")
    false = shutil.which("false")
    assert false is not None
    monkeypatch.setenv("PATH", str(tmp_path))
    dump = tmp_path / "point.sql"
    with pytest.raises(DatenpunktFehler, match="MariaDB-Client fehlt: mariadb-dump"):
        mariadb_transfer(url, dump, restore=False)
    (tmp_path / "mariadb-dump").symlink_to(false)
    with pytest.raises(DatenpunktFehler, match=r"^mariadb-dump fehlgeschlagen\.$"):
        mariadb_transfer(url, dump, restore=False)


def test_pairing_without_mqtt_config_cannot_open(gateway, capsys):
    _, _, cli = gateway
    with pytest.raises(SystemExit, match="1"):
        cli("kopplung", "oeffnen")
    assert "THERMOCTL_MQTT_HOST" in capsys.readouterr().err


@pytest.mark.anyio
async def test_pairing_connection_error_leaves_marker_present(gateway, monkeypatch, capsys):
    _, _, cli = gateway
    async with _broker() as port:
        monkeypatch.setenv("THERMOCTL_MQTT_HOST", "127.0.0.1")
        monkeypatch.setenv("THERMOCTL_MQTT_PORT", str(port))
        # The isolated broker denies a client that does not supply credentials.
        with pytest.raises(SystemExit, match="1"):
            await asyncio.to_thread(cli, "kopplung", "sperren")
        assert "nicht bestätigt" in capsys.readouterr().err
        assert cli("kopplung", "status") == {"gesperrt": True}


@pytest.fixture
def short_matter_path():
    # The bridge uses a UNIX-domain socket under the storage path.
    with TemporaryDirectory(prefix="thermoctl-matter-", dir="/tmp") as temp:
        yield Path(temp) / "matter"


def test_actual_matter_storage_reopens_after_emergency_restore(gateway, short_matter_path):
    db, store, cli = gateway
    node = shutil.which("node")
    directory = Path("matter-bridge").absolute()
    if node is None or not (directory / "node_modules" / "@matter" / "main").is_dir():
        pytest.skip("Matter-Speichertest benötigt Node und npm ci in matter-bridge")
    matter = short_matter_path
    script = """
import { config, virtualHost } from './test/matter.mjs';
import { startBridge } from './service.mjs';
await virtualHost(11);
const bridge = await startBridge(config(process.argv[1], 'mqtt://127.0.0.1:1'), {
    output: () => {}, info: () => {}, warning: () => {},
});
await bridge.close();
"""
    command = [node, "--input-type=module", "-e", script, str(matter)]
    first = subprocess.run(  # noqa: S603 - local interpreter and fixed Matter fixture
        command, cwd=directory, capture_output=True, timeout=30, check=False,
    )
    assert first.returncode == 0, first.stderr.decode()
    manifest = matter / "instance.json"
    identity = json.loads(manifest.read_text())
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY)")
    (matter / "health.sock").touch()
    # Matter's SQLite data must come from its SQLite backup, never from sidecar copies.
    node_store = matter / "thermoctl-bridge"
    (node_store / "storage.db-shm").touch()
    point = cli("erstellen", "--matter", str(matter), "--funkspeicher-gestoppt")["datenpunkt"]
    archived = store / point / "matter"
    assert (archived / "thermoctl-bridge" / "storage.db").is_file()
    assert not (archived / "health.sock").exists()
    assert not (archived / "thermoctl-bridge" / "storage.db-shm").exists()
    manifest.write_text("defekt")
    result = cli(
        "wiederherstellen", point, "--grund", "rollback", "--beschaedigt", "matter",
        "--matter", str(matter), "--dienste-gestoppt",
    )
    assert result["wiederhergestellt"] == ["matter"]
    again = subprocess.run(  # noqa: S603 - local interpreter and fixed Matter fixture
        command, cwd=directory, capture_output=True, timeout=30, check=False,
    )
    assert again.returncode == 0, again.stderr.decode()
    assert json.loads(manifest.read_text()) == identity


def test_restore_refuses_unexpected_entries_at_destination(gateway):
    db, _, cli = gateway
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY)")
    point = cli("erstellen")["datenpunkt"]
    restore = (
        "wiederherstellen", point, "--grund", "migration-fehlgeschlagen", "--dienste-gestoppt",
    )
    sidecar = Path(f"{db}-wal")
    sidecar.mkdir()
    with pytest.raises(SystemExit, match="1"):
        cli(*restore)
    assert sidecar.is_dir()
    sidecar.rmdir()
    assert read_rows(db) == []


class _Uhr(datetime):
    """Wall clock under test control; the gateway may lack an RTC battery."""

    jetzt = datetime(2026, 12, 3, 12, tzinfo=UTC)

    @classmethod
    def now(cls, tz=None):
        return cls.jetzt


@pytest.fixture
def uhr(monkeypatch):
    monkeypatch.setattr(_Uhr, "jetzt", datetime(2026, 12, 3, 12, tzinfo=UTC))
    monkeypatch.setattr("thermoctl.services.datenpunkt.datetime", _Uhr)
    # Only the wall clock: on Linux the boot clock would otherwise take precedence.
    monkeypatch.setattr("thermoctl.services.datenpunkt._boot_clock", lambda: None, raising=False)
    return _Uhr


def _measurements(db, *values):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS measurements (id INTEGER PRIMARY KEY)")
        conn.executemany("INSERT INTO measurements VALUES (?)", [(v,) for v in values])


FAILED = ("--grund", "migration-fehlgeschlagen", "--dienste-gestoppt")


def test_clock_jump_back_never_rotates_the_new_point(gateway, uhr):
    db, store, cli = gateway
    _measurements(db, 1)
    cli("erstellen")
    uhr.jetzt += timedelta(minutes=1)
    second = cli("erstellen")["datenpunkt"]
    # Before NTP, timesyncd only restores the last saved time.
    uhr.jetzt = datetime(2025, 1, 1, tzinfo=UTC)
    third = cli("erstellen")["datenpunkt"]
    assert sorted(p.name for p in store.iterdir() if p.is_dir()) == sorted([second, third])
    uhr.jetzt += timedelta(minutes=30)
    assert cli("wiederherstellen", third, *FAILED)["verlustminuten"] == 30
    # The older point carries a wall time "in the future": no fabricated zero.
    assert cli("wiederherstellen", second, *FAILED)["verlustminuten"] is None


def test_loss_minutes_follow_boot_time_within_the_same_boot(gateway, uhr, monkeypatch):
    db, _, cli = gateway
    _measurements(db, 1)
    clock = iter([("boot-a", 1000.0), ("boot-a", 1600.0), ("boot-b", 5.0)])
    monkeypatch.setattr("thermoctl.services.datenpunkt._boot_clock", lambda: next(clock))
    point = cli("erstellen")["datenpunkt"]
    uhr.jetzt = datetime(2030, 1, 1, tzinfo=UTC)  # NTP corrected a wrong clock
    result = cli("wiederherstellen", point, *FAILED)
    assert (result["verlustminuten"], result["zeitbasis"]) == (10, "laufzeit")
    result = cli("wiederherstellen", point, *FAILED)
    assert result["zeitbasis"] == "uhr"


def test_boot_clock_is_absent_without_a_boot_id(monkeypatch, tmp_path):
    from thermoctl.services import datenpunkt

    monkeypatch.setattr(datenpunkt, "_BOOT_ID", tmp_path / "fehlt")
    assert datenpunkt._boot_clock() is None


def test_replaced_sqlite_db_is_kept_until_the_next_point_or_release(gateway):
    db, _, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _measurements(db, 2)
    kept = [Path(p) for p in cli("wiederherstellen", point, *FAILED)["vorheriger_stand"]]
    assert len(kept) == 1
    assert read_rows(kept[0] / db.name) == [(1,), (2,)]
    assert read_rows(db) == [(1,)]
    cli("kopplung", "status")
    assert kept[0].is_dir()
    cli("erstellen")
    assert not kept[0].exists()
    kept = [Path(p) for p in cli("wiederherstellen", point, *FAILED)["vorheriger_stand"]]
    assert kept[0].is_dir()
    cli("kopplung", "freigeben")
    assert not kept[0].exists()


def test_staging_left_by_a_power_cut_is_removed(gateway):
    db, store, cli = gateway
    _measurements(db, 1)
    cli("kopplung", "status")

    def leftover(path):
        path.mkdir(parents=True)
        (path / ".thermoctl-staging").touch()  # written by every staging directory

    leftover(store / ".datenpunkt-abgebrochen")
    leftover(db.parent / ".datenpunkt-restore-abgebrochen")
    point = cli("erstellen")["datenpunkt"]
    assert not (store / ".datenpunkt-abgebrochen").exists()
    assert not (db.parent / ".datenpunkt-restore-abgebrochen").exists()
    leftover(db.parent / ".datenpunkt-restore-abgebrochen")
    cli("wiederherstellen", point, *FAILED)
    assert not (db.parent / ".datenpunkt-restore-abgebrochen").exists()


def test_point_needs_free_space_and_keeps_the_existing_points(gateway, monkeypatch, capsys):
    db, store, cli = gateway
    _measurements(db, 1)
    points = [cli("erstellen")["datenpunkt"] for _ in range(2)]
    usage = shutil.disk_usage(store)
    monkeypatch.setattr(
        "thermoctl.services.datenpunkt.shutil.disk_usage", lambda path: usage._replace(free=1),
    )
    with pytest.raises(SystemExit, match="1"):
        cli("erstellen")
    assert "freier Platz" in capsys.readouterr().err
    assert sorted(p.name for p in store.iterdir() if p.is_dir()) == sorted(points)


def test_failed_migration_reason_requires_a_db_off_the_code_head(gateway, capsys):
    db, _, cli = gateway
    head = migration_head()
    assert head is not None
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)")
        conn.execute("INSERT INTO alembic_version VALUES (?)", (head,))
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _measurements(db, 2)
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *FAILED)
    assert "Migrationsstand" in capsys.readouterr().err
    assert read_rows(db) == [(1,), (2,)]
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE alembic_version SET version_num = 'neuer_als_der_code'")
    assert cli("wiederherstellen", point, *FAILED)["wiederhergestellt"] == ["db"]
    assert read_rows(db) == [(1,)]


def test_failed_migration_reason_needs_the_migration_directory(
    gateway, monkeypatch, tmp_path, capsys,
):
    db, store, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *FAILED)
    assert "alembic.ini" in capsys.readouterr().err


def test_restore_keeps_owner_and_mode_of_the_replaced_files(gateway, tmp_path):
    db, _, cli = gateway
    _measurements(db, 1)
    z2m = tmp_path / "z2m"
    z2m.mkdir()
    (z2m / "database.db").write_text("vorher")
    cli("kopplung", "sperren")
    paths = ("--z2m", str(z2m))
    point = cli("erstellen", *paths, "--funkspeicher-gestoppt")["datenpunkt"]
    db.chmod(0o640)
    z2m.chmod(0o750)
    owner = db.stat().st_uid, db.stat().st_gid
    cli("wiederherstellen", point, *FAILED)
    cli("wiederherstellen", point, *paths, "--grund", "rollback", "--beschaedigt", "z2m",
        "--dienste-gestoppt")
    assert (db.stat().st_mode & 0o777, (db.stat().st_uid, db.stat().st_gid)) == (0o640, owner)
    assert z2m.stat().st_mode & 0o777 == 0o750


def test_restore_aborts_before_replacing_when_the_owner_cannot_be_kept(
    gateway, monkeypatch, capsys,
):
    db, _, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _measurements(db, 2)

    def refuse(*args, **kwargs):
        raise PermissionError("anderes Konto")

    monkeypatch.setattr("thermoctl.services.datenpunkt.os.chown", refuse)
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *FAILED)
    assert "Konto" in capsys.readouterr().err
    assert read_rows(db) == [(1,), (2,)]


def test_incomplete_mariadb_dump_is_rejected(tmp_path, monkeypatch):
    url = make_url("mysql+pymysql://user:example-secret@127.0.0.1/app")
    tool = tmp_path / "mariadb-dump"
    tool.write_text("#!/bin/sh\nprintf -- '-- MariaDB dump\\nCREATE TABLE `t` (\\n'\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(DatenpunktFehler, match="unvollständig"):
        mariadb_transfer(url, tmp_path / "point.sql", restore=False)


def test_mariadb_client_without_tls_options_connects_like_the_app():
    opts = _mariadb_config(make_url("mysql+pymysql://user@db/app")).splitlines()
    assert "skip-ssl" in opts
    assert "ssl" not in opts


def test_service_start_refuses_an_open_restore(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'halb.db'}")
    with engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE TABLE {RESTORE_MARKER} (id INTEGER PRIMARY KEY)")
    try:
        with pytest.raises(SchemaMismatch, match="Wiederherstellung"):
            check_schema(engine)
    finally:
        engine.dispose()


def test_interrupted_mariadb_restore_blocks_migrations_until_repeated(
    gateway, monkeypatch, settings, capsys,
):
    test_url = os.environ.get("THERMOCTL_DATENPUNKT_TEST_MARIADB_URL", settings.database_url)
    url = make_url(test_url)
    if url.get_backend_name() == "sqlite":
        pytest.skip("MariaDB-Test-URL fehlt")
    _, _, cli = gateway
    schema = f"thermoctl_datenpunkt_{uuid4().hex[:12]}"
    target = url.set(database=schema)
    admin = create_engine(url._replace(database=None))
    with admin.begin() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE `{schema}`")
    engine = create_engine(target)
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", target.render_as_string(hide_password=False))
    real_run = subprocess.run

    def interrupted(command, *args, stdin=None, **kwargs):
        if Path(command[0]).name == "mariadb":
            data = stdin.read()
            # Aborts after the version table: it already reads head again.
            cut = data.index(b"`measurements`")
            real_run(command, input=data[:cut], capture_output=True, check=False)
            raise subprocess.CalledProcessError(1, command)
        return real_run(command, *args, stdin=stdin, **kwargs)

    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE measurements (id INT PRIMARY KEY)")
            conn.exec_driver_sql("INSERT INTO measurements VALUES (1)")
            # The point holds the head of this code; the failed update moved past it.
            conn.exec_driver_sql(
                "CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"
            )
            conn.exec_driver_sql("INSERT INTO alembic_version VALUES (%s)", (migration_head(),))
        point = cli("erstellen")["datenpunkt"]
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE alembic_version SET version_num = 'neuer_als_der_code'")
            conn.exec_driver_sql("INSERT INTO measurements VALUES (2)")
            conn.exec_driver_sql("CREATE TABLE migration_partial (id INT PRIMARY KEY)")
            conn.exec_driver_sql("CREATE VIEW migration_view AS SELECT id FROM measurements")
        with monkeypatch.context() as patch:
            patch.setattr("thermoctl.db.datenpunkt_db.subprocess.run", interrupted)
            with pytest.raises(SystemExit, match="1"):
                cli("wiederherstellen", point, *FAILED)
        capsys.readouterr()
        env = {
            **os.environ,
            "THERMOCTL_DATABASE_URL": target.render_as_string(hide_password=False),
            "THERMOCTL_MIGRATION_LOCK_TIMEOUT_SECONDS": "5",
        }
        migrate = subprocess.run(  # noqa: S603 - local interpreter and fixed Alembic command
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            env=env, capture_output=True, text=True, check=False, timeout=120,
        )
        assert migrate.returncode != 0
        assert "Wiederherstellung" in migrate.stderr
        with engine.connect() as conn:
            assert "user" not in conn.exec_driver_sql("SHOW TABLES").scalars().all()
        with pytest.raises(SystemExit, match="1"):
            cli("erstellen")
        assert "Wiederherstellung" in capsys.readouterr().err
        result = cli("wiederherstellen", point, *FAILED)
        with engine.connect() as conn:
            tables = conn.exec_driver_sql("SHOW TABLES").scalars().all()
            assert sorted(tables) == ["alembic_version", "measurements"]
            assert conn.exec_driver_sql("SELECT id FROM measurements").scalars().all() == [1]
        # The state before the first attempt stays available as a dump.
        (kept,) = result["vorheriger_stand"]
        dump = (Path(kept) / "thermoctl.sql").read_text()
        assert "migration_partial" in dump
        assert re.search(r"INSERT INTO `measurements` VALUES\s*\(1\),\s*\(2\);", dump)
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.exec_driver_sql(f"DROP DATABASE `{schema}`")
        admin.dispose()


def test_restore_refuses_a_radio_target_of_the_wrong_type(gateway, tmp_path, capsys):
    db, _, cli = gateway
    _measurements(db, 1)
    matter = tmp_path / "matter"
    matter.mkdir()
    (matter / "instance.json").write_text("vorher")
    point = cli("erstellen", "--matter", str(matter), "--funkspeicher-gestoppt")["datenpunkt"]
    shutil.rmtree(matter)
    matter.write_text("kein Verzeichnis")
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, "--matter", str(matter), "--grund", "rollback",
            "--beschaedigt", "matter", "--dienste-gestoppt")
    assert "unerwarteten Dateityp" in capsys.readouterr().err
    assert matter.read_text() == "kein Verzeichnis"


def test_missing_targets_are_restored_without_a_kept_state(gateway, tmp_path):
    db, _, cli = gateway
    _measurements(db, 1)
    matter = tmp_path / "matter"
    matter.mkdir()
    (matter / "instance.json").write_text("vorher")
    point = cli("erstellen", "--matter", str(matter), "--funkspeicher-gestoppt")["datenpunkt"]
    db.unlink()
    shutil.rmtree(matter)
    result = cli("wiederherstellen", point, "--matter", str(matter), *FAILED,
                 "--beschaedigt", "matter")
    assert (result["wiederhergestellt"], result["vorheriger_stand"]) == (["db", "matter"], [])
    assert read_rows(db) == [(1,)]
    assert (matter / "instance.json").read_text() == "vorher"


def test_damaged_records_fail_closed_or_rotate_first(gateway, capsys):
    db, store, cli = gateway
    _measurements(db, 1)
    first, second = (cli("erstellen")["datenpunkt"] for _ in range(2))
    # An unreadable manifest gives no creation order: that point goes first.
    (store / second / "manifest.json").write_text("defekt")
    third = cli("erstellen")["datenpunkt"]
    assert sorted(p.name for p in store.iterdir() if p.is_dir()) == sorted([first, third])
    (store / "vor-wiederherstellung.json").write_text('{"pfad": "/"}')
    with pytest.raises(SystemExit, match="1"):
        cli("kopplung", "freigeben")
    assert "aufbewahrten Stände" in capsys.readouterr().err


def test_unusable_time_in_the_manifest_does_not_fail_a_done_restore(gateway):
    db, store, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    manifest = store / point / "manifest.json"
    data = json.loads(manifest.read_text())
    data["zeit"] = {"uhr": "kein Zeitpunkt", "boot": None}
    manifest.write_text(json.dumps(data))
    _measurements(db, 2)
    result = cli("wiederherstellen", point, *FAILED)
    assert (result["verlustminuten"], result["zeitbasis"]) == (None, "unbekannt")
    assert read_rows(db) == [(1,)]


# A release without the use lock holding its database: WAL, one pooled, idle connection.
_RUNNING_SERVICE = """
import sys
from sqlalchemy import create_engine, text
from thermoctl.config import get_settings

engine = create_engine(get_settings().database_url)
with engine.connect() as conn:
    conn.exec_driver_sql("PRAGMA journal_mode=WAL")
    conn.execute(text("SELECT count(*) FROM sqlite_master")).scalar()
print("bereit", flush=True)
sys.stdin.readline()
engine.dispose()
"""


@pytest.mark.parametrize("reason", ["migration-fehlgeschlagen", "db-beschaedigt"])
def test_restore_refuses_while_the_service_still_has_the_database_open(gateway, capsys, reason):
    """Befund 5: --dienste-gestoppt alone is only a claim by the caller."""
    db, store, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _measurements(db, 2)
    service = subprocess.Popen(  # noqa: S603 - own interpreter, fixed script
        [sys.executable, "-c", _RUNNING_SERVICE],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    restore = ("wiederherstellen", point, "--grund", reason, "--dienste-gestoppt")
    try:
        assert service.stdout.readline() == "bereit\n"
        if reason == "db-beschaedigt":
            with db.open("r+b") as handle:
                handle.write(b"defekt" * 20)
        inode, content = db.stat().st_ino, db.read_bytes()
        with pytest.raises(SystemExit, match="1"):
            cli(*restore)
        assert "noch geöffnet" in capsys.readouterr().err
        assert (db.stat().st_ino, db.read_bytes()) == (inode, content)
        assert not list(db.parent.glob(".vor-wiederherstellung-*"))
    finally:
        service.communicate("\n", timeout=30)
    assert cli(*restore)["wiederhergestellt"] == ["db"]
    assert read_rows(db) == [(1,)]


def test_interrupted_sqlite_restore_blocks_migration_and_start(gateway, monkeypatch):
    """Old DB already moved away, new one not yet in place: never start on an empty DB."""
    db, _, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    rename = Path.rename

    def power_cut(self, target):
        if self.name == "db":  # the staged replacement
            raise OSError("Stromausfall")
        return rename(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", power_cut)
        with pytest.raises(SystemExit, match="1"):
            cli("wiederherstellen", point, *FAILED)
    # Never a missing file: a release without the marker check would create an empty one.
    assert read_rows(db) == [(1,)]
    with pytest.raises(DatenpunktFehler, match="unvollständig"):
        create_engine_from_settings(get_settings())  # web, MCP and CLI all open it this way
    migrate = subprocess.run(  # noqa: S603 - own interpreter, fixed arguments
        [sys.executable, "-m", "alembic", "upgrade", "head"], capture_output=True, text=True,
    )
    assert migrate.returncode != 0 and "unvollständig" in migrate.stderr
    engine = create_engine(f"sqlite:///{db}")
    try:
        with pytest.raises(SchemaMismatch, match="unvollständig"):
            check_schema(engine)
    finally:
        engine.dispose()
    assert cli("wiederherstellen", point, *FAILED)["wiederhergestellt"] == ["db"]
    assert read_rows(db) == [(1,)]
    assert not Path(f"{db}.restore-pending").exists()


def test_lock_file_is_never_truncated_or_followed(gateway, tmp_path):
    db, _, cli = gateway
    _measurements(db, 1)
    victim = tmp_path / "opfer"
    victim.write_text("wichtig")
    lock = Path(f"{db}.lock")
    lock.symlink_to(victim)
    with pytest.raises(SystemExit, match="1"):
        cli("erstellen")
    assert victim.read_text() == "wichtig"
    lock.unlink()
    lock.write_text("vorhanden")
    cli("erstellen")
    assert lock.read_text() == "vorhanden"


def test_recreated_database_gets_the_owner_of_its_directory(gateway, monkeypatch):
    db, _, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    db.unlink()
    owners = []
    monkeypatch.setattr(
        "thermoctl.services.datenpunkt.os.chown",
        lambda path, uid, gid, **_: owners.append((uid, gid)),
    )
    assert cli("wiederherstellen", point, *FAILED)["wiederhergestellt"] == ["db"]
    parent = db.parent.stat()
    assert owners and set(owners) == {(parent.st_uid, parent.st_gid)}


# A service started while the files are being swapped: opens, writes one row, reports.
_LATE_SERVICE = """
from sqlalchemy import text
from thermoctl.config import get_settings
from thermoctl.db.engine import create_engine_from_settings

print("start", flush=True)
engine = create_engine_from_settings(get_settings())
with engine.begin() as conn:
    conn.execute(text("INSERT INTO measurements VALUES (42)"))
print("geschrieben", flush=True)
"""


def _python(code):
    return subprocess.Popen(  # noqa: S603 - own interpreter, fixed script
        [sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )


def test_a_service_starting_during_the_swap_waits_and_loses_nothing(gateway, monkeypatch):
    """B1: its writes must land in the restored database, never in the replaced file."""
    from thermoctl.services import datenpunkt

    db, _, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _measurements(db, 2)
    publish = datenpunkt._publish_restore
    late = []

    def publish_with_late_start(*args, **kwargs):
        late.append(_python(_LATE_SERVICE))
        assert late[0].stdout.readline() == "start\n"
        with pytest.raises(subprocess.TimeoutExpired):
            late[0].wait(timeout=5)
        publish(*args, **kwargs)

    monkeypatch.setattr(datenpunkt, "_publish_restore", publish_with_late_start)
    try:
        assert cli("wiederherstellen", point, *FAILED)["wiederhergestellt"] == ["db"]
        out, _ = late[0].communicate(timeout=30)
    finally:
        for process in late:
            process.kill()
    assert out == "geschrieben\n"
    assert read_rows(db) == [(1,), (42,)]


def test_restore_refuses_a_running_service_without_an_open_connection(gateway, capsys):
    db, _, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    service = _python(
        "import sys\n"
        "from thermoctl.config import get_settings\n"
        "from thermoctl.db.engine import create_engine_from_settings\n"
        "engine = create_engine_from_settings(get_settings())\n"
        "print('bereit', flush=True)\n"
        "sys.stdin.readline()\n"
    )
    try:
        assert service.stdout.readline() == "bereit\n"
        with pytest.raises(SystemExit, match="1"):
            cli("wiederherstellen", point, *FAILED)
        assert "Dienste stoppen" in capsys.readouterr().err
    finally:
        service.communicate("\n", timeout=30)
    assert cli("wiederherstellen", point, *FAILED)["wiederhergestellt"] == ["db"]


def test_migration_waits_for_a_running_restore_before_connecting(gateway, monkeypatch):
    db, _, _ = gateway
    monkeypatch.setenv("THERMOCTL_MIGRATION_LOCK_TIMEOUT_SECONDS", "1")
    with open(f"{db}.use-lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        migrate = subprocess.run(  # noqa: S603 - own interpreter, fixed arguments
            [sys.executable, "-m", "alembic", "upgrade", "head"], capture_output=True, text=True,
        )
    assert migrate.returncode != 0
    assert not db.exists()  # not even connected: no file handle on a file being replaced


def test_foreign_directories_with_the_staging_prefix_survive(gateway, tmp_path):
    """B2: only directories this command created itself are cleaned up."""
    db, store, cli = gateway
    _measurements(db, 1)
    matter = tmp_path / "funk" / "matter"
    matter.mkdir(parents=True)
    (matter / "instance.json").write_text("x")
    point = cli("erstellen", "--matter", str(matter), "--funkspeicher-gestoppt")["datenpunkt"]
    foreign = [
        db.parent / ".datenpunkt-restore-fremd",
        matter.parent / ".datenpunkt-restore-fremd",
        store / ".datenpunkt-fremd",
    ]
    for path in foreign:
        path.mkdir()
        (path / "wichtig").write_text("behalten")
    cli("wiederherstellen", point, *FAILED, "--matter", str(matter), "--beschaedigt", "matter")
    cli("erstellen")
    assert [(path / "wichtig").read_text() for path in foreign] == ["behalten"] * 3


@pytest.mark.parametrize("kind", ["hardlink", "fifo"])
def test_lock_file_must_be_a_plain_file_of_its_own(gateway, tmp_path, capsys, kind):
    """B5: type and link count are checked on the opened descriptor."""
    db, _, cli = gateway
    _measurements(db, 1)
    lock = Path(f"{db}.lock")
    if kind == "hardlink":
        victim = tmp_path / "opfer"
        victim.write_text("wichtig")
        os.link(victim, lock)
    else:
        os.mkfifo(lock)
    with pytest.raises(SystemExit, match="1"):
        cli("erstellen")
    assert "Sperrdatei" in capsys.readouterr().err


def test_unknown_arguments_never_start_the_service(gateway, monkeypatch, capsys):
    """B3: a command a release does not know must fail, not start the heating service."""
    monkeypatch.setattr(sys, "argv", ["thermoctl", "datenpunk", "wiederherstellen"])
    with pytest.raises(SystemExit) as stop:
        main()
    assert stop.value.code == 2
    assert "Erlaubt" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["--irgendwas"], ["--irgendwas", "datenpunkt"], ["matter-zones", "--x"], ["serve", "--x"],
])
def test_extra_arguments_never_start_the_service(gateway, monkeypatch, capsys, argv):
    """Neither a leading option nor a trailing word may start the heating service."""
    monkeypatch.setattr(sys, "argv", ["thermoctl", *argv])
    with pytest.raises(SystemExit) as stop:
        main()
    assert stop.value.code == 2
    assert "Erlaubt" in capsys.readouterr().err


INCOMPATIBLE = ("--grund", "migration-nicht-rueckfallfaehig", "--dienste-gestoppt")


@pytest.fixture
def history(tmp_path, monkeypatch):
    """Own migration history: a1 <- b2 (compatible) <- c3 (marked as an exception)."""
    versions = tmp_path / "history" / "versions"
    versions.mkdir(parents=True)
    (tmp_path / "history" / "alembic.ini").write_text("[alembic]\nscript_location = %(here)s\n")
    for revision, down, extra in (
        ("a1", None, ""), ("b2", "a1", ""), ("c3", "b2", 'n_minus_1_ausnahme = "Spalte weg"'),
    ):
        (versions / f"{revision}.py").write_text(
            f"revision = {revision!r}\ndown_revision = {down!r}\n{extra}\n"
        )
    monkeypatch.chdir(tmp_path / "history")


def _stamp(db, revision):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32))")
        conn.execute("DELETE FROM alembic_version")
        conn.execute("INSERT INTO alembic_version VALUES (?)", (revision,))


@pytest.mark.parametrize("before", ["a1", "b2"])
def test_incompatible_migration_that_succeeded_can_be_undone(gateway, history, capsys, before):
    """Concept "Datenkonsistenz": the probe start ran a marked migration and then failed."""
    db, _, cli = gateway
    _stamp(db, before)
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    _measurements(db, 2)
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *FAILED)
    assert "--grund migration-nicht-rueckfallfaehig" in capsys.readouterr().err
    assert cli("wiederherstellen", point, *INCOMPATIBLE)["wiederhergestellt"] == ["db"]
    assert read_rows(db) == [(1,)]


@pytest.mark.parametrize("before, after", [("a1", "b2"), ("a1", "fremd")])
def test_without_a_marked_migration_since_the_point_the_db_stays(
    gateway, history, capsys, before, after,
):
    db, _, cli = gateway
    _stamp(db, before)
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _stamp(db, after)
    _measurements(db, 2)
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *INCOMPATIBLE)
    assert "nicht rückfallfähig gekennzeichnete" in capsys.readouterr().err
    assert read_rows(db) == [(1,), (2,)]


def test_repeating_a_finished_undo_succeeds_and_keeps_newer_data(gateway, history):
    """The watchdog may lose the exit code: the repeat must end with 0 and change nothing."""
    db, _, cli = gateway
    _stamp(db, "b2")
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    assert cli("wiederherstellen", point, *INCOMPATIBLE)["wiederhergestellt"] == ["db"]
    _measurements(db, 3)  # written by the old release afterwards
    assert cli("wiederherstellen", point, *INCOMPATIBLE)["wiederhergestellt"] == []
    assert read_rows(db) == [(1,), (3,)]


@pytest.mark.parametrize("reason", [
    "migration-nicht-rueckfallfaehig", "db-beschaedigt",
])
def test_radio_part_interrupted_after_the_db_can_be_repeated(
    gateway, history, tmp_path, monkeypatch, reason,
):
    db, _, cli = gateway
    _stamp(db, "b2")
    _measurements(db, 1)
    matter = tmp_path / "matter"
    matter.mkdir()
    (matter / "storage.json").write_text("fabric")
    radio = ("--matter", str(matter))
    point = cli("erstellen", *radio, "--funkspeicher-gestoppt")["datenpunkt"]
    if reason == "db-beschaedigt":
        db.write_bytes(b"kaputt" * 200)
    else:
        _stamp(db, "c3")
    restore = ("wiederherstellen", point, "--grund", reason, "--beschaedigt", "matter", *radio,
               "--dienste-gestoppt")
    rename = Path.rename

    def power_cut(self, target):
        if self.name == "matter" and Path(target) == matter:
            raise OSError("Stromausfall")
        return rename(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", power_cut)
        with pytest.raises(SystemExit, match="1"):
            cli(*restore)
    assert cli(*restore)["wiederhergestellt"] == ["matter"]
    assert read_rows(db) == [(1,)]
    assert not Path(f"{matter}.restore-pending").exists()


def test_only_the_point_from_before_the_update_may_undo_a_migration(gateway, history, capsys):
    """A confirmed update's point would also discard data from long confirmed updates."""
    db, _, cli = gateway
    _stamp(db, "b2")
    before = cli("erstellen")["datenpunkt"]
    later = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", later, *INCOMPATIBLE)
    assert before in capsys.readouterr().err


def _refused(cli, capsys, *args):
    capsys.readouterr()
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", *args)
    return capsys.readouterr().err


@pytest.mark.parametrize("seen_by_second_point", ["b2", "c3"])
def test_a_second_point_during_the_update_never_reports_a_false_success(
    gateway, history, capsys, seen_by_second_point,
):
    """Power cut, the watchdog repeats `erstellen`: the new point already holds the update."""
    db, _, cli = gateway
    _stamp(db, "a1")
    _measurements(db, 1)
    before = cli("erstellen")["datenpunkt"]
    _stamp(db, seen_by_second_point)
    _measurements(db, 2)
    second = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    assert before in _refused(cli, capsys, second, *INCOMPATIBLE)
    assert read_rows(db) == [(1,), (2,)]
    cli("erstellen")  # a third one must not rotate the state before the update away
    assert cli("wiederherstellen", before, *INCOMPATIBLE)["wiederhergestellt"] == ["db"]
    assert read_rows(db) == [(1,)]


def test_a_point_taken_only_after_the_migration_is_no_way_back(gateway, history, capsys):
    db, _, cli = gateway
    _stamp(db, "c3")
    point = cli("erstellen")["datenpunkt"]
    assert "vor dem Update" in _refused(cli, capsys, point, *INCOMPATIBLE)


def test_a_confirmed_update_closes_the_way_back(gateway, history, capsys):
    db, _, cli = gateway
    _stamp(db, "b2")
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    _measurements(db, 2)
    cli("kopplung", "freigeben")
    assert "vor dem Update" in _refused(cli, capsys, point, *INCOMPATIBLE)
    assert read_rows(db) == [(1,), (2,)]


def test_failed_migration_reason_refuses_a_point_past_a_marked_migration(
    gateway, history, capsys,
):
    """Restoring a half updated point would also report success for the old release."""
    Path("versions/d4.py").write_text("revision = 'd4'\ndown_revision = 'c3'\n")
    db, _, cli = gateway
    _stamp(db, "b2")
    before = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    second = cli("erstellen")["datenpunkt"]
    assert before in _refused(cli, capsys, second, *FAILED)
    assert cli("wiederherstellen", before, *FAILED)["wiederhergestellt"] == ["db"]


def test_a_second_attempt_never_promotes_a_half_migrated_point(gateway, history, capsys):
    """Review: the rotation dropped the state before the update, a middle one moved up."""
    Path("versions/d4.py").write_text("revision = 'd4'\ndown_revision = 'c3'\n")
    db, _, cli = gateway
    _stamp(db, "a1")
    _measurements(db, 1)
    first = cli("erstellen")["datenpunkt"]
    _stamp(db, "b2")
    half = cli("erstellen")["datenpunkt"]
    assert cli("wiederherstellen", first, *FAILED)["wiederhergestellt"] == ["db"]
    _measurements(db, 3)  # the old release writes again, nobody closed the window
    retry = cli("erstellen")["datenpunkt"]
    _stamp(db, "d4")
    capsys.readouterr()
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", half, *INCOMPATIBLE)
    assert cli("wiederherstellen", retry, *INCOMPATIBLE)["wiederhergestellt"] == ["db"]
    assert read_rows(db) == [(1,), (3,)]


def test_later_points_never_displace_the_one_from_before_the_update(gateway, history, capsys):
    """MariaDB DDL is not transactional: the stamp can still say old on a changed schema."""
    db, _, cli = gateway
    _stamp(db, "b2")
    _measurements(db, 1)
    first = cli("erstellen")["datenpunkt"]
    _measurements(db, 2)  # stands for the half applied migration
    cli("erstellen")
    last = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    assert first in _refused(cli, capsys, last, *INCOMPATIBLE)
    assert cli("wiederherstellen", first, *INCOMPATIBLE)["wiederhergestellt"] == ["db"]
    assert read_rows(db) == [(1,)]


def test_an_unreadable_first_manifest_promotes_no_other_point(gateway, history, capsys):
    db, store, cli = gateway
    _stamp(db, "a1")
    first = cli("erstellen")["datenpunkt"]
    _stamp(db, "b2")
    half = cli("erstellen")["datenpunkt"]
    (store / first / "manifest.json").write_bytes(bytes(16))
    _stamp(db, "c3")
    assert first in _refused(cli, capsys, half, *INCOMPATIBLE)


@pytest.mark.parametrize("content", [b"", b"x", b"\xff", b"{}"])
def test_a_broken_window_file_is_named_and_a_release_removes_it(
    gateway, history, capsys, content,
):
    db, store, cli = gateway
    _stamp(db, "b2")
    cli("erstellen")
    (store / "update-fenster.json").write_bytes(content)
    capsys.readouterr()
    with pytest.raises(SystemExit, match="1"):
        cli("erstellen")
    assert "update-fenster.json" in capsys.readouterr().err
    cli("kopplung", "freigeben")
    point = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    assert cli("wiederherstellen", point, *INCOMPATIBLE)["wiederhergestellt"] == ["db"]


def test_failed_migration_reason_takes_only_the_point_from_before_the_update(
    gateway, history, capsys,
):
    """MariaDB: aborted inside a revision, the later point holds the half changed schema."""
    db, _, cli = gateway
    _stamp(db, "b2")
    _measurements(db, 1)
    first = cli("erstellen")["datenpunkt"]
    _measurements(db, 2)  # stands for the half applied revision
    second = cli("erstellen")["datenpunkt"]
    assert first in _refused(cli, capsys, second, *FAILED)
    assert cli("wiederherstellen", first, *FAILED)["wiederhergestellt"] == ["db"]
    assert read_rows(db) == [(1,)]


def test_an_unchanged_stamp_alone_is_no_finished_undo(gateway, history, capsys):
    """Nothing was restored yet, so the wrong reason must not report success."""
    db, store, cli = gateway
    _stamp(db, "b2")
    point = cli("erstellen")["datenpunkt"]
    _refused(cli, capsys, point, *INCOMPATIBLE)
    assert json.loads((store / "update-fenster.json").read_text())["zurueckgespielt"] is False


def test_create_names_the_point_from_before_the_update(gateway, history):
    db, _, cli = gateway
    _stamp(db, "b2")
    first = cli("erstellen")
    assert first["vor_dem_update"] == first["datenpunkt"]
    _stamp(db, "c3")
    assert cli("erstellen")["vor_dem_update"] == first["datenpunkt"]
    cli("kopplung", "freigeben")
    assert cli("erstellen")["vor_dem_update"] is None


def _fail_the_window_mark(patch):
    """Abort between the replaced database and the note that it was restored."""
    from thermoctl.services import datenpunkt

    real = datenpunkt.write_own

    def write(path, text):
        if path.name == "update-fenster.json":
            raise OSError("Stromausfall")
        real(path, text)

    patch.setattr(datenpunkt, "write_own", write)


@pytest.mark.parametrize("reason", [INCOMPATIBLE, FAILED])
def test_an_abort_before_the_window_mark_leaves_the_call_repeatable(
    gateway, history, monkeypatch, reason,
):
    db, _, cli = gateway
    _stamp(db, "b2")
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    _measurements(db, 2)
    if reason == FAILED:
        Path("versions/d4.py").write_text("revision = 'd4'\ndown_revision = 'c3'\n")
        cli("kopplung", "freigeben")
        _stamp(db, "b2")
        point = cli("erstellen")["datenpunkt"]
        _stamp(db, "c3")
    with monkeypatch.context() as patch:
        _fail_the_window_mark(patch)
        with pytest.raises(SystemExit, match="1"):
            cli("wiederherstellen", point, *reason)
    assert cli("wiederherstellen", point, *reason)["wiederhergestellt"] == ["db"]


def test_no_point_is_taken_while_the_sqlite_database_swap_is_unfinished(
    gateway, history, capsys,
):
    db, _, cli = gateway
    _stamp(db, "b2")
    first = cli("erstellen")["datenpunkt"]
    Path(f"{db}.restore-pending").touch()
    capsys.readouterr()
    with pytest.raises(SystemExit, match="1"):
        cli("erstellen")
    assert "unvollständig" in capsys.readouterr().err
    assert cli("kopplung", "status") == {"gesperrt": False}
    assert first


@pytest.fixture
def mariadb_schema(gateway, monkeypatch, settings):
    """A schema of its own on the real server; skipped without a MariaDB URL."""
    test_url = os.environ.get("THERMOCTL_DATENPUNKT_TEST_MARIADB_URL", settings.database_url)
    url = make_url(test_url)
    if url.get_backend_name() == "sqlite":
        pytest.skip("MariaDB-Test-URL fehlt")
    schema = f"thermoctl_datenpunkt_{uuid4().hex[:12]}"
    target = url.set(database=schema)
    admin = create_engine(url._replace(database=None))
    with admin.begin() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE `{schema}`")
    engine = create_engine(target)
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", target.render_as_string(hide_password=False))
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.exec_driver_sql(f"DROP DATABASE `{schema}`")
        admin.dispose()


def _mariadb_stamp(engine, revision, row):
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) PRIMARY KEY)"
        )
        conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS measurements (id INT PRIMARY KEY)")
        conn.exec_driver_sql("DELETE FROM alembic_version")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES (%s)", (revision,))
        conn.exec_driver_sql("INSERT INTO measurements VALUES (%s)", (row,))


def _mariadb_state(engine):
    with engine.connect() as conn:
        return (
            conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar(),
            conn.exec_driver_sql("SELECT id FROM measurements ORDER BY id").scalars().all(),
        )


def test_mariadb_incompatible_migration_can_be_undone_once(
    gateway, mariadb_schema, history, capsys,
):
    _, _, cli = gateway
    _mariadb_stamp(mariadb_schema, "b2", 1)
    before = cli("erstellen")["datenpunkt"]
    _mariadb_stamp(mariadb_schema, "c3", 2)
    second = cli("erstellen")["datenpunkt"]
    assert before in _refused(cli, capsys, second, *INCOMPATIBLE)
    assert _mariadb_state(mariadb_schema) == ("c3", [1, 2])
    assert cli("wiederherstellen", before, *INCOMPATIBLE)["wiederhergestellt"] == ["db"]
    assert _mariadb_state(mariadb_schema) == ("b2", [1])
    _mariadb_stamp(mariadb_schema, "b2", 3)  # the old release writes again
    assert cli("wiederherstellen", before, *INCOMPATIBLE)["wiederhergestellt"] == []
    assert _mariadb_state(mariadb_schema) == ("b2", [1, 3])


def test_mariadb_release_keeps_the_dump_while_a_restore_is_unfinished(
    gateway, mariadb_schema, history,
):
    _, _, cli = gateway
    _mariadb_stamp(mariadb_schema, "b2", 1)
    point = cli("erstellen")["datenpunkt"]
    _mariadb_stamp(mariadb_schema, "c3", 2)
    (kept,) = cli("wiederherstellen", point, *INCOMPATIBLE)["vorheriger_stand"]
    with mariadb_schema.begin() as conn:
        conn.exec_driver_sql(f"CREATE TABLE {RESTORE_MARKER} (id INT PRIMARY KEY)")
    cli("kopplung", "freigeben")
    assert (Path(kept) / "thermoctl.sql").is_file()


def test_a_missing_database_is_not_created_by_the_check(gateway, history, capsys):
    db, _, cli = gateway
    _stamp(db, "b2")
    point = cli("erstellen")["datenpunkt"]
    db.unlink()
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *INCOMPATIBLE)
    assert not db.exists()


def _radio_point(tmp_path, cli):
    matter = tmp_path / "matter"
    matter.mkdir()
    (matter / "storage.json").write_text("fabric")
    radio = ("--matter", str(matter))
    point = cli("erstellen", *radio, "--funkspeicher-gestoppt")["datenpunkt"]
    return matter, ("wiederherstellen", point, "--grund", "rollback", "--beschaedigt", "matter",
                    *radio, "--dienste-gestoppt")


@pytest.mark.parametrize("cleanup", [("kopplung", "freigeben"), ("erstellen",)])
def test_replaced_state_stays_while_a_restore_is_unfinished(
    gateway, tmp_path, monkeypatch, cleanup,
):
    """It is the only copy of the replaced radio keys until the repeat has run."""
    db, _, cli = gateway
    _measurements(db, 1)
    matter, restore = _radio_point(tmp_path, cli)
    rename = Path.rename

    def power_cut(self, target):
        if self.name == "matter" and Path(target) == matter:
            raise OSError("Stromausfall")
        return rename(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", power_cut)
        with pytest.raises(SystemExit, match="1"):
            cli(*restore)
    kept = list(tmp_path.glob(".vor-wiederherstellung-*"))
    assert kept
    cli(*cleanup)
    assert all(path.exists() for path in kept)


def test_no_marker_stays_when_nothing_was_moved(gateway, tmp_path, monkeypatch):
    """A storage that cannot be renamed (mount point) is untouched: do not block it."""
    db, _, cli = gateway
    _measurements(db, 1)
    matter, restore = _radio_point(tmp_path, cli)
    rename = Path.rename

    def busy(self, target):
        if self == matter:
            raise OSError("Device or resource busy")
        return rename(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", busy)
        with pytest.raises(SystemExit, match="1"):
            cli(*restore)
    assert (matter / "storage.json").read_text() == "fabric"
    assert not Path(f"{matter}.restore-pending").exists()


def test_a_database_without_a_stamp_is_not_replaced(gateway, history, capsys):
    """Unknown current state is no proof of a marked migration: keep the data."""
    db, _, cli = gateway
    _stamp(db, "b2")
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("DROP TABLE alembic_version")
    _measurements(db, 2)
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *INCOMPATIBLE)
    assert "nicht rückfallfähig gekennzeichnete" in capsys.readouterr().err
    assert read_rows(db) == [(1,), (2,)]


def test_point_without_a_recorded_revision_says_so(gateway, history, capsys):
    db, store, cli = gateway
    _stamp(db, "b2")
    point = cli("erstellen")["datenpunkt"]
    manifest = store / point / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    del data["revision"]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    _stamp(db, "c3")
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", point, *INCOMPATIBLE)
    assert "nennt keinen Migrationsstand" in capsys.readouterr().err


def test_interrupted_undo_of_an_incompatible_migration_can_be_repeated(
    gateway, history, monkeypatch,
):
    """After the swap the DB already carries the old revision; the retry must still run."""
    db, _, cli = gateway
    _stamp(db, "b2")
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    _stamp(db, "c3")
    unlink = Path.unlink

    def power_cut(self, missing_ok=False):
        if self.name.endswith(".restore-pending"):
            raise OSError("Stromausfall")
        return unlink(self, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", power_cut)
        with pytest.raises(SystemExit, match="1"):
            cli("wiederherstellen", point, *INCOMPATIBLE)
    assert cli("wiederherstellen", point, *INCOMPATIBLE)["wiederhergestellt"] == ["db"]
    assert not Path(f"{db}.restore-pending").exists()


def test_interrupted_radio_swap_is_marked_and_not_backed_up(
    gateway, tmp_path, monkeypatch, capsys,
):
    """The directory is briefly gone: a point of an empty or new store must not rotate in."""
    db, _, cli = gateway
    _measurements(db, 1)
    z2m = tmp_path / "z2m"
    z2m.mkdir()
    (z2m / "database.db").write_text("netz")
    cli("kopplung", "sperren")
    radio = ("--z2m", str(z2m))
    point = cli("erstellen", *radio, "--funkspeicher-gestoppt")["datenpunkt"]
    restore = ("wiederherstellen", point, "--grund", "rollback", "--beschaedigt", "z2m", *radio,
               "--dienste-gestoppt")
    rename = Path.rename

    def power_cut(self, target):
        if self.name == "z2m" and Path(target) == z2m:  # the staged replacement
            raise OSError("Stromausfall")
        return rename(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", power_cut)
        with pytest.raises(SystemExit, match="1"):
            cli(*restore)
    marker = tmp_path / "z2m.restore-pending"
    assert marker.exists()
    z2m.mkdir()  # what a restarted radio service would leave behind
    capsys.readouterr()
    with pytest.raises(SystemExit, match="1"):
        cli("erstellen", *radio, "--funkspeicher-gestoppt")
    assert "unvollständig" in capsys.readouterr().err
    assert cli(*restore)["wiederhergestellt"] == ["z2m"]
    assert not marker.exists()
    assert (z2m / "database.db").read_text() == "netz"


@pytest.mark.parametrize("command, words", [
    ("wiederherstellen", ("--dienste-gestoppt", "Neustart", "Webdienst")),
    ("erstellen", ("--funkspeicher-gestoppt", "Zigbee2MQTT und Matter")),
])
def test_promise_options_explain_themselves(gateway, monkeypatch, capsys, command, words):
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.setattr(
        sys, "argv", ["thermoctl", "datenpunkt", "--ablage", "x", command, "--help"],
    )
    with pytest.raises(SystemExit):
        main()
    text = capsys.readouterr().out
    assert all(word in text for word in words), text


def test_unexpected_errors_name_the_next_step(gateway, capsys):
    db, _, cli = gateway
    _measurements(db, 1)
    cli("erstellen")
    with pytest.raises(SystemExit, match="1"):
        cli("wiederherstellen", "20260101T000000.000000Z-000000000000", *FAILED)
    err = capsys.readouterr().err
    assert "FileNotFoundError" in err and "Pfade und Rechte prüfen" in err


def test_a_restore_as_root_hands_its_files_back_to_the_store_owner(gateway, monkeypatch):
    """N1: root-owned leftovers would block every later command of the service account."""
    db, store, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    chown = os.chown
    adopted = set()

    def record(path, uid, gid, **kwargs):
        adopted.add(Path(path).name)
        chown(path, uid, gid, **kwargs)

    monkeypatch.setattr("thermoctl.services.datenpunkt.os.chown", record)
    cli("wiederherstellen", point, *FAILED)
    kept = next(db.parent.glob(".vor-wiederherstellung-*"))
    assert {kept.name, "vor-wiederherstellung.json", ".lock"} <= adopted


def test_interrupted_restore_of_a_missing_database_still_blocks_the_start(gateway, monkeypatch):
    """N4: also without a previous file nothing may start on an empty database."""
    db, _, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    db.unlink()
    rename = Path.rename

    def power_cut(self, target):
        if self.name == "db":
            raise OSError("Stromausfall")
        return rename(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", power_cut)
        with pytest.raises(SystemExit, match="1"):
            cli("wiederherstellen", point, *FAILED)
    with pytest.raises(DatenpunktFehler, match="unvollständig"):
        create_engine_from_settings(get_settings())
    assert cli("wiederherstellen", point, *FAILED)["wiederhergestellt"] == ["db"]
    assert read_rows(db) == [(1,)]


@pytest.mark.parametrize(
    "planted", ["kopplung.gesperrt", "vor-wiederherstellung.json.neu", ".lock"],
)
def test_a_root_run_never_writes_through_a_planted_link(gateway, tmp_path, planted):
    """N8: the service account can write the store; a later root run must not follow it."""
    db, store, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    victim = tmp_path / "opfer"
    victim.write_text("wichtig")
    (store / planted).unlink(missing_ok=True)
    (store / planted).symlink_to(victim)
    for command in (("kopplung", "sperren"), ("wiederherstellen", point, *FAILED)):
        try:
            cli(*command)
        except SystemExit:
            pass
    assert victim.read_text() == "wichtig"


def test_an_unremovable_replaced_state_does_not_block_later_commands(gateway, monkeypatch):
    """N7: left in a root-owned directory, the service account cannot delete it."""
    db, store, cli = gateway
    _measurements(db, 1)
    point = cli("erstellen")["datenpunkt"]
    cli("wiederherstellen", point, *FAILED)
    kept = next(db.parent.glob(".vor-wiederherstellung-*"))
    rmtree = shutil.rmtree

    def refuse(path, *args, **kwargs):
        if Path(path) == kept:
            raise PermissionError(13, "fremder Ordner")
        rmtree(path, *args, **kwargs)

    monkeypatch.setattr("thermoctl.services.datenpunkt.shutil.rmtree", refuse)
    second = cli("erstellen")["datenpunkt"]
    assert cli("kopplung", "freigeben") == {"gesperrt": False}
    assert kept.exists() and (store / point).exists() and (store / second).exists()
    monkeypatch.setattr("thermoctl.services.datenpunkt.shutil.rmtree", rmtree)
    cli("kopplung", "freigeben")
    assert not kept.exists()  # still recorded, removed once it can be


def test_mariadb_abort_before_the_window_mark_leaves_the_call_repeatable(
    gateway, mariadb_schema, history, monkeypatch,
):
    _, _, cli = gateway
    _mariadb_stamp(mariadb_schema, "b2", 1)
    point = cli("erstellen")["datenpunkt"]
    _mariadb_stamp(mariadb_schema, "c3", 2)
    with monkeypatch.context() as patch:
        _fail_the_window_mark(patch)
        with pytest.raises(SystemExit, match="1"):
            cli("wiederherstellen", point, *INCOMPATIBLE)
    assert cli("wiederherstellen", point, *INCOMPATIBLE)["wiederhergestellt"] == ["db"]
    assert _mariadb_state(mariadb_schema) == ("b2", [1])
