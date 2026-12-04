"""Checks at startup whether the database schema matches the code.

Without this check, the service fails at the first query of its lifecycle with a
sixty-line SQLAlchemy traceback whose most informative line reads `no such table:
user` -- correct, but useless: it does not say that a migration is missing, and
certainly not which command helps. An outdated schema is even more unpleasant,
because it does not fail at startup but at some later point, at a column that does
not yet exist.

The container migrates itself (`docker/entrypoint.sh`), a local `uvicorn` start does
not. That is exactly where this case occurs.
"""

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import Column, Connection, Engine, String, Table, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError

from thermoctl.db.base import Base
from thermoctl.db.datenpunkt_db import restore_pending

if TYPE_CHECKING:
    from alembic.script import ScriptDirectory

log = logging.getLogger(__name__)

COMMAND = "alembic upgrade head"

# Alembic head of the last published release before this state (v0.29.0). Only an
# upgrade starting at this revision or after it records a rollback: Expand/Contract
# lets the release after next drop what this one still reads, unmarked. An image
# older than the last release must therefore never start on the upgraded schema.
# Release step: after tagging vX, set this to the head of vX. The CI job
# `vorgaenger` turns red until it matches the head of the previous release image.
ROLLBACK_BASE_REVISION = "5b71f2d0c9e4"

# Written by Alembic after a completed upgrade. The pair is specific to the
# schema that was installed before the upgrade and the stamp it left behind.
rollback_compatibility = Table(
    "schema_rollback_compatibility",
    Base.metadata,
    Column("revision", String(32), primary_key=True),
    Column("previous_revision", String(32), nullable=False),
)


class SchemaMismatch(RuntimeError):
    """The service cannot start because the schema is missing or outdated."""


def migration_head() -> str | None:
    """The target revision according to the migration directory, or None if it
    cannot be found.

    The directory lives outside the package and is only shipped where it is
    needed (repository, container image). Whoever installs thermoctl merely as a
    wheel does not have it -- the comparison is then simply skipped, instead of
    triggering a false alarm.
    """
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory
    except ImportError:  # pragma: no cover - alembic is a hard dependency
        return None

    ini_path = Path("alembic.ini")
    if not ini_path.is_file():
        return None
    try:
        directory = ScriptDirectory.from_config(Config(str(ini_path)))
        heads = directory.get_heads()
    except Exception:  # pragma: no cover - a broken configuration is no reason to abort startup
        return None
    # Multiple heads would be an error in the history, not in this database.
    return heads[0] if len(heads) == 1 else None


def database_heads(engine: Engine) -> tuple[str, ...]:
    """All recorded revisions; an absent or unreadable stamp yields no heads."""
    try:
        with engine.connect() as db_connection:
            return tuple(db_connection.scalars(text("SELECT version_num FROM alembic_version")))
    except SQLAlchemyError:
        return ()


def database_state(engine: Engine) -> str | None:
    """The recorded revision for the startup check, or None without a stamp."""
    heads = database_heads(engine)
    return heads[0] if heads else None


def may_record_rollback(
    scripts: ScriptDirectory, previous: str, base: str = ROLLBACK_BASE_REVISION
) -> bool:
    """Whether a completed upgrade from ``previous`` may permit a rollback to it.

    Only if ``previous`` is the base or one of its descendants (a state on main
    between two releases). Before the base, unknown, or no base in this history:
    in doubt, no rollback.
    """
    from alembic.script.revision import RevisionError

    try:
        return any(
            revision.revision == base for revision in scripts.iterate_revisions(previous, "base")
        )
    except RevisionError:
        return False


def allows_schema_rollback(
    connection: Connection, heads: tuple[str, ...], local_head: str
) -> bool:
    if len(heads) != 1 or not inspect(connection).has_table(rollback_compatibility.name):
        return False
    return connection.scalar(
        select(rollback_compatibility.c.previous_revision).where(
            rollback_compatibility.c.revision == heads[0]
        )
    ) == local_head


def check_schema(engine: Engine) -> None:
    """Require the current schema or a newer one permitting this rollback.

    If the head cannot be determined, only the absence of the schema is checked --
    better one check fewer than one that blocks at the wrong moment.
    """
    with engine.connect() as connection:
        pending = restore_pending(connection)
    if pending:
        raise SchemaMismatch(
            "Eine Datenpunkt-Wiederherstellung ist unvollständig. Sie mit derselben "
            "Kennung wiederholen, bevor der Dienst startet."
        )
    heads = database_heads(engine)
    if not heads:
        if not inspect(engine).has_table("user"):
            raise SchemaMismatch(
                f"Die Datenbank hat kein Schema. Vor dem ersten Start einmal '{COMMAND}' "
                "ausführen; das Container-Abbild erledigt das selbst."
            )
        # Tables without an Alembic stamp: this is how the test suite creates its
        # schema (`Base.metadata.create_all()`). This is no reason to abort startup --
        # only the version comparison then has no basis.
        log.warning(
            "Das Schema wurde nicht über Alembic angelegt, der Versionsvergleich entfällt"
        )
        return

    head = migration_head()
    if head is None:
        log.debug("Migrationsverzeichnis nicht gefunden, Versionsvergleich entfällt")
        return
    if heads == (head,):
        return
    with engine.connect() as connection:
        if allows_schema_rollback(connection, heads, head):
            log.warning("N−1-Rückfall: Code %s läuft mit Datenbankschema %s", head, heads[0])
            return
    raise SchemaMismatch(
        f"Das Datenbankschema steht auf {', '.join(heads)}, der Code erwartet {head}. "
        f"Ist die Datenbank älter: '{COMMAND}' ausführen. Ist sie neuer (Rückfall auf "
        "eine ältere Version), fehlt eine gültige Rückfallfreigabe: Sie entsteht nur durch "
        "ein vollständig abgeschlossenes Upgrade ohne N−1-Ausnahme und verfällt bei Stamp, "
        "Downgrade oder einem abgebrochenen Upgrade. Dann die neuere Version wieder starten "
        "oder die Datensicherung von vor dem Upgrade zurückspielen."
    )
