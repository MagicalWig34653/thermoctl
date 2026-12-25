"""Backend-specific operations for the gateway data point."""

import sqlite3
import subprocess
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, Connection

from thermoctl.db.migration_lock import migration_lock, sqlite_migration_lock

# Present while a MariaDB restore is incomplete; migrations and startup refuse it.
RESTORE_MARKER = "datenpunkt_wiederherstellung_offen"
# PyMySQL bounds only the TCP connect by default: a server that accepts and then
# stays silent would hang the watchdog's call forever.
_PROBE_TIMEOUT_S = 10


class DatenpunktFehler(RuntimeError):
    """An operation could not safely complete."""


def restore_pending(connection: Connection) -> bool:
    """Whether an interrupted restore left this schema incomplete."""
    url = connection.engine.url
    if url.get_backend_name() == "sqlite" and url.database:
        if restore_marker(Path(url.database)).exists():
            return True
    return inspect(connection).has_table(RESTORE_MARKER)


def restore_marker(target: Path) -> Path:
    """Exists while a SQLite database or a radio storage directory is being swapped."""
    return Path(f"{target}.restore-pending")


def sqlite_path(url: URL) -> Path:
    if url.drivername not in {"sqlite", "sqlite+pysqlite"} or not url.database:
        raise DatenpunktFehler("Dateibasierte SQLite-Datenbank erforderlich.")
    if url.database == ":memory:" or url.query:
        raise DatenpunktFehler("Dateibasierte SQLite-URL ohne URI-Optionen erforderlich.")
    return Path(url.database).absolute()


@contextmanager
def database_lock(url: URL, *, require_innodb: bool = False) -> Iterator[None]:
    if url.get_backend_name() == "sqlite":
        with sqlite_migration_lock(str(url.set(database=str(sqlite_path(url))))):
            yield
    else:
        # No read timeout on the connection below: GET_LOCK waits on purpose.
        mariadb_restore_pending(url)
        engine = create_engine(url._replace(database=None))
        try:
            with engine.connect() as conn, migration_lock(conn, str(url)):
                if require_innodb:
                    unsupported = conn.execute(text("""
                        SELECT 1 FROM information_schema.TABLES
                        WHERE TABLE_SCHEMA = :schema AND TABLE_TYPE = 'BASE TABLE'
                          AND ENGINE <> 'InnoDB' LIMIT 1
                    """), {"schema": mariadb_database(url)}).scalar()
                    conn.commit()
                    if unsupported:
                        raise DatenpunktFehler("Konsistenter MariaDB-Dump erfordert InnoDB.")
                yield
        finally:
            engine.dispose()


def sqlite_require_closed(file: Path) -> None:
    """Refuse to replace a database another process still has open.

    Every WAL connection, even an idle one, holds a read lock on SQLite's shared
    byte range (part of the file format, 0x40000002 + 510). Asking for the write
    lock needs no readable content, so it also works on a damaged database.
    Closing any descriptor drops this process's POSIX locks on the file: call
    it only while this process holds no connection to the database.
    """
    import fcntl

    if not file.is_file():
        return
    with file.open("r+b") as handle:
        try:
            fcntl.lockf(handle, fcntl.LOCK_EX | fcntl.LOCK_NB, 510, 0x40000002)
        except (BlockingIOError, PermissionError):
            raise DatenpunktFehler(
                "Die SQLite-Datenbank ist noch geöffnet; zuerst alle Dienste stoppen."
            ) from None


def sqlite_valid(file: Path) -> bool:
    try:
        with closing(sqlite3.connect(file.as_uri() + "?mode=rw", uri=True)) as conn:
            # SQLite builds may omit constraint checks on a read-only handle.
            conn.execute("PRAGMA query_only=ON")
            return conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    except sqlite3.DatabaseError as error:
        # Permissions, locking and general I/O errors do not establish corruption.
        code = getattr(error, "sqlite_errorcode", 0) & 0xff
        if code in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
            return False
        raise


def sqlite_backup(source: Path, target: Path) -> None:
    deadline = monotonic() + 120

    def progress(status: int, remaining: int, total: int) -> None:
        if monotonic() >= deadline:  # pragma: no cover - operational timeout
            raise DatenpunktFehler("Zeitlimit für das SQLite-Online-Backup erreicht.")

    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original,
        closing(sqlite3.connect(target)) as backup,
    ):
        # Keep a read snapshot while other connections continue to write in WAL mode.
        original.execute("BEGIN")
        original.execute("PRAGMA schema_version").fetchone()
        original.backup(backup, pages=128, progress=progress)
        # Deliver a self-contained file even when the source runs in WAL mode.
        backup.execute("PRAGMA journal_mode=DELETE")
    target.chmod(0o600)
    if not sqlite_valid(target):
        raise DatenpunktFehler("SQLite-integrity_check des Datenpunkts fehlgeschlagen.")


def mariadb_database(url: URL) -> str:
    if url.drivername not in {"mysql+pymysql", "mariadb+pymysql"} or not url.database:
        raise DatenpunktFehler("MariaDB-Datenbank mit PyMySQL erforderlich.")
    if url.database.startswith("-") or url.database.lower() in {
        "information_schema", "mysql", "performance_schema", "sys",
    }:
        raise DatenpunktFehler("Datenpunkt erfordert ein eigenes MariaDB-Anwendungsschema.")
    return url.database


def _option(value: str) -> str:
    return '"' + (
        value.replace("\\", "\\\\").replace('"', '\\"')
        .replace("\n", "\\n").replace("\r", "\\r")
    ) + '"'


def _mariadb_config(url: URL) -> str:
    allowed = {
        "charset": "default-character-set", "unix_socket": "socket",
        "ssl_ca": "ssl-ca", "ssl_cert": "ssl-cert", "ssl_key": "ssl-key",
    }
    options = {
        "protocol": "socket" if "unix_socket" in url.query else "tcp",
        "host": url.host or "localhost",
        "port": str(url.port or 3306),
        "user": url.username or "",
        "password": url.password or "",
    }
    # Implied: the client always checks certificate and name (`ssl-verify-server-cert`).
    implied = {
        key for key in ("ssl_verify_identity", "ssl_verify_cert") if url.query.get(key) == "true"
    }
    if set(url.query) - allowed.keys() - implied or any(
        not isinstance(value, str) for value in url.query.values()
    ):
        raise DatenpunktFehler("MariaDB-Verbindungsoptionen für den Datenpunkt nicht unterstützt.")
    for key, option in allowed.items():
        value = url.query.get(key)
        if isinstance(value, str):
            options[option] = value
    tls = any(key.startswith("ssl_") for key in url.query)
    if tls and "ssl_ca" not in url.query:
        raise DatenpunktFehler("Für den MariaDB-Datenpunkt mit TLS ist ssl_ca erforderlich.")
    # Without ssl_* the application (PyMySQL) connects without TLS; the client must
    # match it, or a server without TLS would fail only during an update.
    tls_option = "ssl-verify-server-cert" if tls else "skip-ssl"
    return "[client]\n" + tls_option + "\n" + "\n".join(
        f"{key}={_option(value)}" for key, value in options.items()
    ) + "\n"


def mariadb_transfer(url: URL, path: Path, *, restore: bool) -> None:
    database = mariadb_database(url)
    tool = "mariadb" if restore else "mariadb-dump"
    with NamedTemporaryFile(mode="w", encoding="utf-8") as opts:
        opts.write(_mariadb_config(url))
        opts.flush()
        command = [tool, f"--defaults-file={opts.name}"]
        try:
            # Credentials are confined to the private option file. The dump names
            # no schema; `mariadb_restore` decides where it is loaded.
            if restore:
                with path.open("rb") as dump:
                    subprocess.run(  # noqa: S603 - fixed executable, no shell
                        [*command, "--binary-mode", "--local-infile=0", database],
                        stdin=dump, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                        check=True, timeout=600,
                    )
            else:
                path.touch(mode=0o600)
                with path.open("wb") as dump:
                    subprocess.run(  # noqa: S603 - fixed executable, no shell
                        [*command, "--single-transaction", "--quick", "--skip-lock-tables",
                         "--no-tablespaces", database],
                        stdin=subprocess.DEVNULL, stdout=dump, stderr=subprocess.PIPE,
                        check=True, timeout=600,
                    )
        except FileNotFoundError as error:
            raise DatenpunktFehler(f"MariaDB-Client fehlt: {tool}.") from error
        except subprocess.SubprocessError as error:
            # Client diagnostics can contain SQL values; keep them out of CLI/logs.
            raise DatenpunktFehler(f"{tool} fehlgeschlagen.") from error
    if not restore and not _dump_completed(path):
        raise DatenpunktFehler("mariadb-dump unvollständig (Endzeile fehlt).")


def _dump_completed(path: Path) -> bool:
    with path.open("rb") as dump:
        dump.seek(max(0, path.stat().st_size - 512))
        return b"\n-- Dump completed" in dump.read()


def mariadb_size(url: URL) -> int:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            size = conn.execute(text("""
                SELECT COALESCE(SUM(DATA_LENGTH + INDEX_LENGTH), 0)
                FROM information_schema.TABLES WHERE TABLE_SCHEMA = :schema
            """), {"schema": mariadb_database(url)}).scalar()
        return int(size or 0)
    finally:
        engine.dispose()


def mariadb_restore_pending(url: URL) -> bool:
    """Also the reachability check: every data point call asks this first."""
    engine = create_engine(url, connect_args={"read_timeout": _PROBE_TIMEOUT_S})
    try:
        with engine.connect() as conn:
            return restore_pending(conn)
    finally:
        engine.dispose()


def _quote(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def mariadb_restore(
    url: URL, dump: Path, previous: Path | None, done: Callable[[], None] = lambda: None,
) -> None:
    """Replace the schema contents; refuse migrations until the load succeeded.

    MariaDB commits DDL implicitly, so the load cannot be one transaction. The
    marker table is created before anything is dropped and removed only after a
    complete load. `migrations/env.py` and the startup check refuse to work on a
    schema that still has it, so an interrupted load is never migrated afresh.
    `done` runs after the load and before the marker goes: if it fails, the
    restore still counts as unfinished.
    """
    database = mariadb_database(url)
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            if previous is not None:
                mariadb_transfer(url, previous, restore=False)
            conn.exec_driver_sql(
                f"CREATE TABLE IF NOT EXISTS {_quote(RESTORE_MARKER)} (id INT PRIMARY KEY)"
            )
            objects = conn.execute(text("""
                SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES
                WHERE TABLE_SCHEMA = :schema AND TABLE_NAME <> :marker
            """), {"schema": database, "marker": RESTORE_MARKER}).all()
            conn.commit()
            views = [_quote(name) for name, kind in objects if kind == "VIEW"]
            tables = [_quote(name) for name, kind in objects if kind != "VIEW"]
            conn.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
            if views:
                conn.exec_driver_sql("DROP VIEW " + ", ".join(views))
            if tables:
                conn.exec_driver_sql("DROP TABLE " + ", ".join(tables))
        mariadb_transfer(url, dump, restore=True)
        done()
        with engine.connect() as conn:
            conn.exec_driver_sql(f"DROP TABLE {_quote(RESTORE_MARKER)}")
    finally:
        engine.dispose()
