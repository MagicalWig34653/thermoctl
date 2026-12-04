from contextlib import nullcontext
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import Connection

from thermoctl.config import get_settings
from thermoctl.db.base import Base
from thermoctl.db.datenpunkt_db import restore_pending
from thermoctl.db import models  # noqa: F401 — lädt alle Modelle in die Metadaten
from thermoctl.db.migration_lock import migration_lock, sqlite_use_lock

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().database_url)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    verbindungswerk = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    # Before connecting: no file handle on a database that a restore is replacing.
    nutzung = sqlite_use_lock(config.get_main_option("sqlalchemy.url") or "")
    with nutzung or nullcontext(), verbindungswerk.connect() as verbindung:
        # Verhindert, dass eine zweite, gleichzeitig gestartete Nachbildung
        # dieselbe Datenbank parallel migriert (docs/STATUS.md, offener Punkt).
        # Wirkt für jeden Alembic-Aufruf, auch von Hand -- nicht nur beim
        # Containerstart -- weil sie hier sitzt und nicht im Entrypoint.
        with migration_lock(verbindung, config.get_main_option("sqlalchemy.url")):
            if restore_pending(verbindung):
                # Nach einem abgebrochenen MariaDB-Einspielen nie auf ein leeres
                # oder halbes Schema migrieren -- die Heizung liefe ohne Zonen.
                raise RuntimeError(
                    "Datenpunkt-Wiederherstellung unvollständig; mit derselben Kennung "
                    "wiederholen, bevor migriert wird."
                )
            # Die Prüfung beginnt implizit eine Transaktion; die Migration braucht
            # eine frische.
            verbindung.rollback()
            if verbindung.dialect.name == "sqlite":
                # pysqlite beginnt im Standardmodus bei DDL keine Transaktion.
                # Auch CREATE TABLE der Batch-Kopie und Versionszeile müssen
                # gemeinsam zurückrollen, wenn eine spätere Revision fehlschlägt.
                with verbindung.begin():
                    verbindung.exec_driver_sql("BEGIN IMMEDIATE")
                    _migrate(verbindung, transactional_ddl=True)
            else:
                _migrate(verbindung, transactional_ddl=False)


def _migrate(connection: Connection, *, transactional_ddl: bool) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
        transactional_ddl=transactional_ddl,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
