"""Private, local data points for Gateway updates."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from uuid import uuid4

from sqlalchemy.engine import URL

from thermoctl.db.datenpunkt_db import (
    DatenpunktFehler,
    database_lock,
    mariadb_database,
    mariadb_transfer,
    sqlite_backup,
    sqlite_path,
    sqlite_valid,
)

POINT_NAME = re.compile(r"[0-9]{8}T[0-9]{6}\.[0-9]{6}Z-[0-9a-f]{12}")
PAIRING_LOCK = "kopplung.gesperrt"
PAIRING_CLOSED = "geschlossen\n"
_SQLITE_SIDECARS = ("-wal", "-shm", "-journal")


def sync_path(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def locked_store(root: Path) -> Iterator[None]:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_mode & 0o077:
        raise DatenpunktFehler("Die Datenpunkt-Ablage muss ein privates Verzeichnis (0700) sein.")
    with (root / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise DatenpunktFehler("Ein anderer Datenpunkt-Befehl läuft bereits.") from error
        yield


def _db_name(url: URL) -> str:
    if url.get_backend_name() == "sqlite":
        return "thermoctl.sqlite"
    mariadb_database(url)
    return "thermoctl.sql"


def _check_paths(root: Path, url: URL, radio: dict[str, Path]) -> None:
    paths = [root, *radio.values()]
    if url.get_backend_name() == "sqlite":
        paths.append(sqlite_path(url))
    seen: list[Path] = []
    for path in paths:
        if path.is_symlink():
            raise DatenpunktFehler("Datenpunkt-Pfade dürfen keine Symlinks sein.")
        canonical = path.resolve()
        if any(canonical.is_relative_to(p) or p.is_relative_to(canonical) for p in seen):
            raise DatenpunktFehler("Ablage, Datenbank und Funkspeicher müssen getrennt sein.")
        seen.append(canonical)


def _paths(path: Path) -> Iterator[Path]:
    """Accept only regular files and real directories in a data point."""
    mode = path.lstat().st_mode
    if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
        raise DatenpunktFehler("Datenpunkt darf nur reguläre Dateien und Verzeichnisse enthalten.")
    yield path
    if stat.S_ISDIR(mode):
        for child in sorted(path.iterdir()):
            yield from _paths(child)


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    for entry in _paths(path):
        filename = str(entry.relative_to(path)).encode()
        digest.update(len(filename).to_bytes(4, "big") + filename)
        if entry.is_dir():
            digest.update(b"D")
        else:
            with entry.open("rb") as file:
                digest.update(b"F" + hashlib.file_digest(file, "sha256").digest())
    return digest.hexdigest()


def _sync_tree(path: Path) -> None:
    for entry in reversed(list(_paths(path))):
        sync_path(entry)


def _copy_radio(name: str, source: Path, target: Path) -> None:
    if not source.is_dir() or source.is_symlink():
        raise DatenpunktFehler(f"Funkspeicher {name} fehlt oder ist kein Verzeichnis.")

    def copy_dir(current: Path, dest: Path) -> None:
        dest.mkdir(mode=0o700)
        for file in current.iterdir():
            if current == source:
                transient = {"instance-lock", "control.sock", "health.sock", "last-error.json"}
                if name == "matter" and file.name in transient:
                    continue
                if name == "z2m" and file.name == "log":
                    continue
            mode = file.lstat().st_mode
            output = dest / file.name
            if name == "matter" and current.relative_to(source) == Path("thermoctl-bridge"):
                if file.name == "storage.db" and stat.S_ISREG(mode):
                    sqlite_backup(file, output)
                    continue
                if file.name in {f"storage.db{suffix}" for suffix in _SQLITE_SIDECARS}:
                    continue
            if stat.S_ISDIR(mode):
                copy_dir(file, output)
            elif stat.S_ISREG(mode):
                shutil.copyfile(file, output)
                output.chmod(0o600)
            else:
                raise DatenpunktFehler(f"Funkspeicher {name} enthält keine reguläre Datei.")

    copy_dir(source, target)


def create_point(root: Path, url: URL, radio: dict[str, Path]) -> dict[str, object]:
    _check_paths(root, url, radio)
    if "z2m" in radio:
        marker = root / PAIRING_LOCK
        if not marker.is_file() or marker.read_text(encoding="utf-8") != PAIRING_CLOSED:
            raise DatenpunktFehler("Vor dem Zigbee-Datenpunkt die Kopplung sperren und schließen.")
    db_name = _db_name(url)
    created = datetime.now(UTC)
    name = f"{created:%Y%m%dT%H%M%S.%fZ}-{uuid4().hex[:12]}"
    # Close all files and sync the directory before making the point visible.
    with TemporaryDirectory(prefix=".datenpunkt-", dir=root) as temporary:
        stage = Path(temporary) / name
        stage.mkdir(mode=0o700)
        with database_lock(url, require_innodb=True):
            if db_name == "thermoctl.sqlite":
                sqlite_backup(sqlite_path(url), stage / db_name)
            else:
                mariadb_transfer(url, stage / db_name, restore=False)
        for radio_name, path in radio.items():
            _copy_radio(radio_name, path, stage / radio_name)
        checksums = {part: _digest(stage / part) for part in (db_name, *radio)}
        (stage / "manifest.json").write_text(json.dumps({
            "version": 1,
            "datenpunkt": name,
            "mariadb_schema": url.database if db_name == "thermoctl.sql" else None,
            "sha256": checksums,
        }), encoding="utf-8")
        _sync_tree(stage)
        stage.rename(root / name)
        sync_path(root)

    points = sorted(
        (path for path in root.iterdir()
         if POINT_NAME.fullmatch(path.name) and not path.is_symlink() and path.is_dir()),
        reverse=True,
    )
    for old in points[2:]:
        shutil.rmtree(old)
    sync_path(root)
    return {"datenpunkt": name, "gesichert": ["db", *radio]}


def _publish_restore(staged: Path, target: Path, sidecars: tuple[str, ...] = ()) -> None:
    """Replace a stopped component. Keep the previous files if publication fails."""
    old_files = [target, *(Path(f"{target}{suffix}") for suffix in sidecars)]
    old_files = [path for path in old_files if path.exists() or path.is_symlink()]
    expected_type = stat.S_ISREG if staged.is_file() else stat.S_ISDIR
    if any(not expected_type(path.lstat().st_mode) for path in old_files):
        raise DatenpunktFehler("Wiederherstellungsziel hat einen unerwarteten Dateityp.")
    previous = Path(mkdtemp(prefix=".vor-datenpunkt-", dir=target.parent))
    for old in old_files:
        old.rename(previous / old.name)
    sync_path(previous)
    # This boundary ensures that WAL/journal files from the previous DB cannot
    # reappear alongside the replacement after a power interruption.
    sync_path(target.parent)
    staged.rename(target)
    sync_path(target.parent)
    shutil.rmtree(previous)
    sync_path(target.parent)


def restore_point(
    root: Path, url: URL, name: str, *, reason: str, damaged: list[str], radio: dict[str, Path],
) -> dict[str, object]:
    if not POINT_NAME.fullmatch(name):
        raise DatenpunktFehler("Ungültige Datenpunkt-Kennung.")
    created = datetime.strptime(name[:23], "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=UTC)
    _check_paths(root, url, radio)
    db_name = _db_name(url)
    db_requested = reason != "rollback"
    point = root / name
    parts = ([db_name] if db_requested else []) + damaged
    if point.is_symlink() or (point / "manifest.json").is_symlink():
        raise DatenpunktFehler("Ungültiger Datenpunkt.")
    manifest = json.loads((point / "manifest.json").read_text(encoding="utf-8"))
    schema = url.database if db_name == "thermoctl.sql" else None
    if (
        not isinstance(manifest, dict)
        or manifest.get("version") != 1
        or manifest.get("datenpunkt") != name
        or manifest.get("mariadb_schema") != schema
        or not isinstance(manifest.get("sha256"), dict)
    ):
        raise DatenpunktFehler("Datenpunkt passt nicht zur konfigurierten Datenbank.")
    for part in parts:
        expected = manifest["sha256"].get(part)
        if expected is None or expected != _digest(point / part):
            raise DatenpunktFehler(f"Datenpunkt für {part} fehlt oder ist beschädigt.")

    restored = []
    if db_requested:
        with database_lock(url):
            if db_name == "thermoctl.sqlite":
                target = sqlite_path(url)
                if reason == "db-beschaedigt" and target.exists() and sqlite_valid(target):
                    raise DatenpunktFehler("SQLite-integrity_check meldet keine Beschädigung.")
                # Copy to the target filesystem, then publish by rename.
                with TemporaryDirectory(prefix=".datenpunkt-restore-", dir=target.parent) as temp:
                    stage = Path(temp) / "db"
                    sqlite_backup(point / db_name, stage)
                    sync_path(stage)
                    _publish_restore(stage, target, _SQLITE_SIDECARS)
            else:
                mariadb_transfer(url, point / db_name, restore=True)
        restored.append("db")
    for part in damaged:
        dest = radio[part]
        with TemporaryDirectory(prefix=".datenpunkt-restore-", dir=dest.parent) as temp:
            stage = Path(temp) / part
            shutil.copytree(point / part, stage)
            _sync_tree(stage)
            _publish_restore(stage, dest)
        restored.append(part)
    elapsed = (datetime.now(UTC) - created).total_seconds()
    return {"wiederhergestellt": restored, "verlustminuten": round(max(0.0, elapsed) / 60, 2)}
