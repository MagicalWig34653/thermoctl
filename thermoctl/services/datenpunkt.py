"""Private, local data points for Gateway updates."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from alembic.util import CommandError
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

from thermoctl.db.datenpunkt_db import (
    DatenpunktFehler,
    database_lock,
    mariadb_database,
    mariadb_restore,
    mariadb_restore_pending,
    mariadb_size,
    mariadb_transfer,
    restore_marker,
    sqlite_backup,
    sqlite_path,
    sqlite_require_closed,
    sqlite_valid,
)
from thermoctl.db.migration_lock import sqlite_use_lock
from thermoctl.db.schema_state import database_heads, migration_head

POINT_NAME = re.compile(r"[0-9]{8}T[0-9]{6}\.[0-9]{6}Z-[0-9a-f]{12}")
PAIRING_LOCK = "kopplung.gesperrt"
PAIRING_CLOSED = "geschlossen\n"
_SQLITE_SIDECARS = ("-wal", "-shm", "-journal")
MANIFEST_VERSION = 2
# Replaced states, kept until the next successful point or `kopplung freigeben`.
KEPT = "vor-wiederherstellung.json"
# Which point holds the state from before the running update, until `kopplung freigeben`.
WINDOW = "update-fenster.json"
_KEPT_PREFIX = ".vor-wiederherstellung-"
_STAGING = ".datenpunkt-"
_RESTORE_STAGING = ".datenpunkt-restore-"
_STAGING_MARK = ".thermoctl-staging"
# Room the running service keeps for its own writes while a point is staged.
_SPACE_MARGIN = 64 * 1024 * 1024
_BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def _boot_clock() -> tuple[str, float] | None:
    """Boot id and time since boot: immune to wall-clock jumps within one boot."""
    try:
        boot_id = _BOOT_ID.read_text(encoding="ascii").strip()
        return boot_id, time.clock_gettime(getattr(time, "CLOCK_BOOTTIME"))  # noqa: B009
    except (OSError, AttributeError):  # no Linux boot id, e.g. during development
        return None


def _loss(then: dict[str, object]) -> tuple[float | None, str]:
    """Minutes since the point was taken, or None if no clock can tell.

    A gateway without RTC battery starts with the last saved time until NTP
    corrects it. Within one boot the boot time is reliable; across a reboot only
    the wall clock remains, and a negative span proves it wrong.
    """
    boot, now_boot = then.get("boot"), _boot_clock()
    try:
        if isinstance(boot, list) and now_boot is not None and boot[0] == now_boot[0]:
            return round((now_boot[1] - float(boot[1])) / 60, 2), "laufzeit"
        elapsed = (datetime.now(UTC) - datetime.fromisoformat(str(then["uhr"]))).total_seconds()
    except (TypeError, ValueError, IndexError):
        # Reported after the restore already happened: never turn it into a failure.
        return None, "unbekannt"
    if elapsed < 0:
        return None, "unbekannt"
    return round(elapsed / 60, 2), "uhr"


def sync_path(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_own(path: Path, text: str) -> None:
    """Write through a fresh file and rename: never through a link planted at `path`.

    The service account can write the store and the storage directories, while a
    restore may run as root.
    """
    temp = path.with_name(f"{path.name}.neu")
    temp.unlink(missing_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(temp, flags, 0o644), "w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    temp.replace(path)
    sync_path(path.parent)


@contextmanager
def locked_store(root: Path) -> Iterator[None]:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_mode & 0o077:
        raise DatenpunktFehler("Die Datenpunkt-Ablage muss ein privates Verzeichnis (0700) sein.")
    flags = os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW
    with os.fdopen(os.open(root / ".lock", flags, 0o600), "rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise DatenpunktFehler("Ein anderer Datenpunkt-Befehl läuft bereits.") from error
        try:
            yield
        finally:
            _hand_back(root)


def _hand_back(root: Path) -> None:
    """Give what this command created to the owner of the storage it lies in.

    A restore may run as root; the next command runs as the service account and
    must be able to read the store and to remove the replaced states. Works on
    directory descriptors and never follows links: the account can write here.
    """
    owner = root.stat()
    with suppress(PermissionError):  # not root: everything is our own already
        for _, directories, files, descriptor in os.fwalk(root):
            for name in (*directories, *files):
                os.chown(
                    name, owner.st_uid, owner.st_gid,
                    dir_fd=descriptor, follow_symlinks=False,
                )
    for kept in _kept(root):
        if kept.name.startswith(_KEPT_PREFIX) and kept.exists():
            parent = kept.parent.stat()
            with suppress(PermissionError):
                os.chown(kept, parent.st_uid, parent.st_gid, follow_symlinks=False)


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


@contextmanager
def _staging(parent: Path, prefix: str) -> Iterator[Path]:
    """A temporary directory that says it is ours, so a later run may remove it."""
    with TemporaryDirectory(prefix=prefix, dir=parent) as temporary:
        (Path(temporary) / _STAGING_MARK).touch(mode=0o600)
        yield Path(temporary)


def _remove_staging(parent: Path, prefix: str) -> None:
    """Remove staging directories a power cut left behind (under the store lock).

    The parents of the database and radio storage are not ours: the name alone
    proves nothing, only the mark `_staging` wrote does.
    """
    for path in parent.glob(f"{prefix}*"):
        if path.is_dir() and not path.is_symlink() and (path / _STAGING_MARK).is_file():
            shutil.rmtree(path)


def _remove_stale(root: Path, url: URL, radio: dict[str, Path]) -> None:
    _remove_staging(root, _STAGING)
    targets = list(radio.values())
    if url.get_backend_name() == "sqlite":
        targets.append(sqlite_path(url))
    for parent in {target.parent for target in targets}:
        _remove_staging(parent, _RESTORE_STAGING)


def _kept(root: Path) -> list[Path]:
    try:
        data = json.loads((root / KEPT).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        raise DatenpunktFehler("Verzeichnis der aufbewahrten Stände ist beschädigt.")
    return [Path(item) for item in data]


def _write_kept(root: Path, kept: list[Path]) -> None:
    write_own(root / KEPT, json.dumps([str(path) for path in kept]))


def _keep(root: Path, parent: Path) -> Path:
    """A recorded directory for a replaced state, on the target's filesystem."""
    kept = Path(mkdtemp(prefix=_KEPT_PREFIX, dir=parent))
    _write_kept(root, [*_kept(root), kept])
    sync_path(parent)
    return kept


def discard_kept(root: Path, *, keep_dumps: bool = False) -> None:
    """`keep_dumps`: a MariaDB load is unfinished, so its dump in the store stays."""
    remaining = []
    for path in _kept(root):
        if path.name.startswith(_KEPT_PREFIX) and path.is_dir() and not path.is_symlink():
            if (keep_dumps and path.parent == root) or any(path.parent.glob("*.restore-pending")):
                # A restore beside it is unfinished: this may be the only original.
                remaining.append(path)
                continue
            try:
                shutil.rmtree(path)
            except PermissionError:
                # In a directory of another account: keep it listed, never block
                # the next point or the pairing release over leftover files.
                remaining.append(path)
    if remaining:
        _write_kept(root, remaining)
    else:
        (root / KEPT).unlink(missing_ok=True)
        sync_path(root)


def _points(root: Path) -> list[Path]:
    return [
        path for path in root.iterdir()
        if POINT_NAME.fullmatch(path.name) and not path.is_symlink() and path.is_dir()
    ]


def _sequence(point: Path) -> int:
    """Creation order from the manifest; never from the wall-clock name."""
    manifest = point / "manifest.json"
    try:
        value = None if manifest.is_symlink() else json.loads(
            manifest.read_text(encoding="utf-8")
        ).get("folge")
    except (OSError, ValueError, AttributeError):
        return -1
    return value if isinstance(value, int) else -1


def _window(root: Path) -> dict[str, object] | None:
    """The open update window: written once, never derived from the surviving points.

    `datenpunkt` and `revision` name the state before the update of the code
    `code_head`; `zurueckgespielt` says that exactly this state has been restored.
    """
    try:
        data = json.loads((root / WINDOW).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        data = None
    if not (
        isinstance(data, dict)
        and all(isinstance(data.get(key), str) for key in ("code_head", "revision", "datenpunkt"))
        and isinstance(data.get("zurueckgespielt"), bool)
    ):
        raise DatenpunktFehler(
            f"{WINDOW} in der Ablage ist beschädigt; „kopplung freigeben“ verwirft sie. Der Stand "
            "vor dem Update ist dann nicht mehr bekannt: vorher von Hand entscheiden."
        )
    return data


def _open_window(root: Path, name: str, revision: str | None, head: str | None) -> None:
    """Record a new point as the state before an update, if none is recorded yet.

    A later point never takes over: during an update even an unchanged revision may
    sit on a changed schema (MariaDB DDL). Only a different code, or a restore of
    the recorded state, starts over.
    """
    if head is None or revision is None or revision == head:
        return
    window = _window(root)
    if window is None or window["code_head"] != head or window["zurueckgespielt"]:
        write_own(root / WINDOW, json.dumps({
            "code_head": head, "revision": revision, "datenpunkt": name, "zurueckgespielt": False,
        }))


def _size(path: Path) -> int:
    if not path.is_dir() or path.is_symlink():
        return path.stat().st_size if path.is_file() else 0
    return sum(
        entry.lstat().st_size for entry in path.rglob("*") if stat.S_ISREG(entry.lstat().st_mode)
    )


def _check_space(root: Path, url: URL, radio: dict[str, Path]) -> None:
    if url.get_backend_name() == "sqlite":
        db = sqlite_path(url)
        needed = _size(db) + _size(Path(f"{db}-wal"))
    else:
        needed = mariadb_size(url)
    needed += sum(_size(path) for path in radio.values())
    if shutil.disk_usage(root).free < needed + _SPACE_MARGIN:
        raise DatenpunktFehler("Zu wenig freier Platz in der Ablage für den Datenpunkt.")


def _code_head() -> str:
    head = migration_head()
    if head is None:
        raise DatenpunktFehler(
            "Migrationsstand nicht prüfbar: alembic.ini fehlt im Arbeitsverzeichnis (Abbild: /app)."
        )
    return head


def _restore_interrupted(url: URL) -> bool:
    if url.get_backend_name() == "sqlite":
        return restore_marker(sqlite_path(url)).exists()
    # An interrupted load may already have restored the version table.
    return mariadb_restore_pending(url)


def _revision(url: URL) -> str | None:
    """The single Alembic revision stamped in the database, if there is one."""
    if url.get_backend_name() == "sqlite" and not sqlite_path(url).exists():
        return None  # connecting would create an empty file
    engine = create_engine(url)
    try:
        heads = database_heads(engine)
    finally:
        engine.dispose()
    return heads[0] if len(heads) == 1 else None


def _marked_migration_between(revision: str, current: str | None) -> bool:
    """Whether a migration marked `n_minus_1_ausnahme` lies between two revisions.

    Needs the migration directory of the image that ran it (see docs/datenpunkt.md).
    """
    if current is None:
        return False
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    try:
        applied = list(scripts.iterate_revisions(current, revision))
    except (CommandError, RevisionError):
        return False
    return any(getattr(script.module, "n_minus_1_ausnahme", None) for script in applied)


def _undo_needs_db(root: Path, url: URL, name: str, revision: object) -> bool:
    """Whether `migration-nicht-rueckfallfaehig` still has to replace the database.

    Only the point from before the update is accepted. False means the database
    already is at its revision, so a repeat (lost exit code, unfinished radio
    part) ends successfully without touching newer data.
    """
    head = _code_head()
    if not isinstance(revision, str):
        raise DatenpunktFehler(
            "Der Datenpunkt nennt keinen Migrationsstand; ob seitdem eine nicht rückfallfähige "
            "Migration lief, ist nicht prüfbar. Die Datenbank bleibt, wie sie ist."
        )
    window = _window(root)
    if window is None or window["code_head"] != head:
        raise DatenpunktFehler(
            "Zum laufenden Update gibt es keinen Datenpunkt von vor dem Update (nach der "
            "Migration erstellt oder schon mit „kopplung freigeben“ abgeschlossen). Die "
            "Datenbank bleibt, wie sie ist."
        )
    if name != window["datenpunkt"]:
        raise DatenpunktFehler(
            f"Mit diesem Grund nur den Datenpunkt {window['datenpunkt']} zurückspielen: Er hält "
            "den Stand vor dem Update."
        )
    if _restore_interrupted(url):
        return True
    current = _revision(url)
    if current == revision and window["zurueckgespielt"]:
        return False  # a repeat; without a restore the stamp alone proves nothing
    if not _marked_migration_between(revision, current):
        raise DatenpunktFehler(
            "Seit dem Datenpunkt ist keine als nicht rückfallfähig gekennzeichnete Migration "
            "erkennbar. Bei fehlgeschlagener Migration: --grund migration-fehlgeschlagen; bei "
            "beschädigter Datei: --grund db-beschaedigt; sonst bleibt die Datenbank "
            "(--grund rollback)."
        )
    return True


def _refuse_later_point(root: Path, name: str) -> None:
    """A later point may hold a half changed schema and would still report success."""
    window = _window(root)
    if window and window["code_head"] == _code_head() and window["datenpunkt"] != name:
        raise DatenpunktFehler(
            f"Zum laufenden Update nur den Datenpunkt {window['datenpunkt']} zurückspielen: Er "
            "hält den Stand vor dem Update, spätere können schon geänderte Daten enthalten."
        )


def _db_done_radio_open(url: URL, radio: dict[str, Path], damaged: list[str]) -> bool:
    """A repeat of `db-beschaedigt` whose SQLite part succeeded before a radio part broke."""
    target = sqlite_path(url) if url.get_backend_name() == "sqlite" else None
    return (
        target is not None
        and any(restore_marker(radio[part]).exists() for part in damaged)
        and not restore_marker(target).exists()
        and target.exists() and sqlite_valid(target)
    )


def _migration_failed(url: URL) -> bool:
    """Whether the database is off the head of the code running this command.

    The watchdog runs this from the image that created the point (see
    docs/datenpunkt.md): a migration that stopped half way is off its head.
    """
    head = _code_head()
    if _restore_interrupted(url):
        return True
    if url.get_backend_name() == "sqlite":
        target = sqlite_path(url)
        if not target.exists() or not sqlite_valid(target):
            return True
    return _revision(url) != head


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
    for radio_name, path in radio.items():
        if restore_marker(path).exists():
            raise DatenpunktFehler(
                f"Die Wiederherstellung von {radio_name} ist unvollständig. Zuerst denselben "
                "Aufruf „wiederherstellen“ wiederholen."
            )
    _remove_stale(root, url, radio)
    if _restore_interrupted(url):
        raise DatenpunktFehler("Eine Datenpunkt-Wiederherstellung ist unvollständig.")
    _check_space(root, url, radio)
    sequence = max((_sequence(point) for point in _points(root)), default=-1) + 1
    head = migration_head()
    _window(root)  # a broken window file stops here, before anything is written
    created, boot = datetime.now(UTC), _boot_clock()
    name = f"{created:%Y%m%dT%H%M%S.%fZ}-{uuid4().hex[:12]}"
    # Close all files and sync the directory before making the point visible.
    with _staging(root, _STAGING) as temporary:
        stage = temporary / name
        stage.mkdir(mode=0o700)
        with database_lock(url, require_innodb=True):
            if db_name == "thermoctl.sqlite":
                sqlite_backup(sqlite_path(url), stage / db_name)
            else:
                mariadb_transfer(url, stage / db_name, restore=False)
            # After the copy: connecting first would create a missing SQLite file.
            revision = _revision(url)
        for radio_name, path in radio.items():
            _copy_radio(radio_name, path, stage / radio_name)
        checksums = {part: _digest(stage / part) for part in (db_name, *radio)}
        (stage / "manifest.json").write_text(json.dumps({
            "version": MANIFEST_VERSION,
            "datenpunkt": name,
            "folge": sequence,
            "zeit": {"uhr": created.isoformat(), "boot": list(boot) if boot else None},
            "mariadb_schema": url.database if db_name == "thermoctl.sql" else None,
            "revision": revision,
            "sha256": checksums,
        }), encoding="utf-8")
        _sync_tree(stage)
        stage.rename(root / name)
        sync_path(root)

    _open_window(root, name, revision, head)
    # The new point always stays, whatever the clock says. Beside it stays the state
    # from before an open update, else the most recently created other point.
    others = sorted(
        (point for point in _points(root) if point.name != name), key=_sequence, reverse=True,
    )
    window = _window(root)
    before = root / str(window["datenpunkt"]) if window else None
    second = before if before in others else next(iter(others), None)
    for old in others:
        if old != second:
            shutil.rmtree(old)
    sync_path(root)
    discard_kept(root)
    return {
        "datenpunkt": name,
        "gesichert": ["db", *radio],
        # The one the `migration-…` reasons accept; may be an earlier point.
        "vor_dem_update": window["datenpunkt"] if window and window["code_head"] == head else None,
    }


def release_update(root: Path, url: URL) -> None:
    """The update is confirmed or rolled back: close its window, drop replaced states.

    While a restore is unfinished neither happens: the same call must stay possible,
    and the replaced state may be the only original.
    """
    pending = _restore_interrupted(url)
    if not pending and not any(
        any(path.parent.glob("*.restore-pending")) for path in _kept(root)
    ):
        (root / WINDOW).unlink(missing_ok=True)  # unread: this also removes a broken one
        sync_path(root)
    discard_kept(root, keep_dumps=pending and url.get_backend_name() != "sqlite")


def _publish_restore(
    staged: Path, target: Path, keep: Callable[[], Path], sidecars: tuple[str, ...] = (),
    marker: Path | None = None, done: Callable[[], None] = lambda: None,
) -> None:
    """Replace a stopped component and keep the replaced files (see `discard_kept`)."""
    old_files = [target, *(Path(f"{target}{suffix}") for suffix in sidecars)]
    old_files = [path for path in old_files if path.exists() or path.is_symlink()]
    expected_type = stat.S_ISREG if staged.is_file() else stat.S_ISDIR
    if any(not expected_type(path.lstat().st_mode) for path in old_files):
        raise DatenpunktFehler("Wiederherstellungsziel hat einen unerwarteten Dateityp.")
    # The service must still open its files, also when the watchdog runs as root.
    owner = (old_files[0] if old_files else target.parent).lstat()
    try:
        for entry in _paths(staged):
            os.chown(entry, owner.st_uid, owner.st_gid)
    except PermissionError as error:
        raise DatenpunktFehler(
            "Wiederherstellung unter dem Konto ausführen, dem der Speicher gehört."
        ) from error
    fresh = marker is not None and not marker.exists()
    if marker:
        # Until the new file is in place, nothing may start on an empty database.
        write_own(marker, "")
    if old_files:
        moved = False
        try:
            staged.chmod(stat.S_IMODE(owner.st_mode))
            previous = keep()
            for old in old_files:
                if old == target and old.is_file():
                    # The database path never goes missing: a release that does not
                    # know the marker would create an empty database there.
                    os.link(old, previous / old.name)
                else:
                    old.rename(previous / old.name)
                    moved = True
        except OSError:
            # Nothing is gone (e.g. a storage that is a mount point): do not block it.
            if marker and fresh and not moved:
                marker.unlink(missing_ok=True)
            raise
        sync_path(previous)
        # This boundary ensures that WAL/journal files from the previous DB cannot
        # reappear alongside the replacement after a power interruption.
        sync_path(target.parent)
    staged.rename(target)
    sync_path(target.parent)
    done()  # while the marker still stands: a failure here leaves the call repeatable
    if marker:
        marker.unlink(missing_ok=True)
        sync_path(marker.parent)


def restore_point(
    root: Path, url: URL, name: str, *, reason: str, damaged: list[str], radio: dict[str, Path],
) -> dict[str, object]:
    if not POINT_NAME.fullmatch(name):
        raise DatenpunktFehler("Ungültige Datenpunkt-Kennung.")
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
        or manifest.get("version") != MANIFEST_VERSION
        or manifest.get("datenpunkt") != name
        or manifest.get("mariadb_schema") != schema
        or not isinstance(manifest.get("sha256"), dict)
        or not isinstance(manifest.get("zeit"), dict)
        or not isinstance(manifest["zeit"].get("uhr"), str)
    ):
        raise DatenpunktFehler("Datenpunkt passt nicht zur konfigurierten Datenbank.")
    for part in parts:
        expected = manifest["sha256"].get(part)
        if expected is None or expected != _digest(point / part):
            raise DatenpunktFehler(f"Datenpunkt für {part} fehlt oder ist beschädigt.")
    _remove_stale(root, url, radio)
    if reason == "migration-fehlgeschlagen" and not _migration_failed(url):
        raise DatenpunktFehler(
            "Die Datenbank steht auf dem Migrationsstand des Codes; keine fehlgeschlagene "
            "Migration erkennbar. Scheitert die neue Version im Beobachtungsfenster nach einer "
            "nicht rückfallfähigen Migration: --grund migration-nicht-rueckfallfaehig."
        )
    elif reason == "migration-fehlgeschlagen":
        _refuse_later_point(root, name)
    if reason == "migration-nicht-rueckfallfaehig":
        db_requested = _undo_needs_db(root, url, name, manifest.get("revision"))
    elif reason == "db-beschaedigt" and _db_done_radio_open(url, radio, damaged):
        db_requested = False

    restored = []

    def note_window() -> None:
        window = _window(root) if reason.startswith("migration-") else None
        if window and window["datenpunkt"] == name:
            # Known clean again: a repeat succeeds, the next `erstellen` may start over.
            write_own(root / WINDOW, json.dumps({**window, "zurueckgespielt": True}))

    if db_requested:
        # Exclusive until the new files are in place: no service can open them meanwhile.
        with database_lock(url), sqlite_use_lock(str(url), exclusive=True) or nullcontext():
            if db_name == "thermoctl.sqlite":
                target = sqlite_path(url)
                if (
                    reason == "db-beschaedigt" and target.exists() and sqlite_valid(target)
                    and not restore_marker(target).exists()
                ):
                    raise DatenpunktFehler("SQLite-integrity_check meldet keine Beschädigung.")
                # Copy to the target filesystem, then publish by rename.
                with _staging(target.parent, _RESTORE_STAGING) as temp:
                    stage = temp / "db"
                    sqlite_backup(point / db_name, stage)
                    sync_path(stage)
                    # Last check before the rename: writes to the replaced file would be lost.
                    sqlite_require_closed(target)
                    _publish_restore(
                        stage, target, partial(_keep, root, target.parent), _SQLITE_SIDECARS,
                        restore_marker(target), note_window,
                    )
            else:
                # After an interrupted load the first attempt already kept the state.
                previous = None if mariadb_restore_pending(url) else _keep(root, root) / db_name
                mariadb_restore(url, point / db_name, previous, note_window)
        restored.append("db")
    for part in damaged:
        dest = radio[part]
        with _staging(dest.parent, _RESTORE_STAGING) as temp:
            stage = temp / part
            shutil.copytree(point / part, stage)
            _sync_tree(stage)
            _publish_restore(
                stage, dest, partial(_keep, root, dest.parent),
                marker=restore_marker(dest),
            )
        restored.append(part)
    minutes, basis = _loss(manifest["zeit"])
    return {
        "wiederhergestellt": restored,
        "verlustminuten": minutes,
        "zeitbasis": basis,
        "vorheriger_stand": [str(path) for path in _kept(root)],
    }
