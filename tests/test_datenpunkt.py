"""CLI tests with real databases and files, independent of the plant."""

import asyncio
import fcntl
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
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
from thermoctl.db.migration_lock import migration_lock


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
