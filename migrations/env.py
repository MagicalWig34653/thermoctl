from logging.config import fileConfig

from alembic import context
from alembic.runtime.migration import MigrationContext, MigrationInfo
from sqlalchemy import engine_from_config, inspect, pool

from thermoctl.config import get_settings
from thermoctl.db.base import Base
from thermoctl.db import models  # noqa: F401 — lädt alle Modelle in die Metadaten
from thermoctl.db.migration_lock import migration_lock
from thermoctl.db.schema_state import allows_schema_rollback, rollback_compatibility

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
    with verbindungswerk.connect() as verbindung:
        # Verhindert, dass eine zweite, gleichzeitig gestartete Nachbildung
        # dieselbe Datenbank parallel migriert (docs/STATUS.md, offener Punkt).
        # Wirkt für jeden Alembic-Aufruf, auch von Hand -- nicht nur beim
        # Containerstart -- weil sie hier sitzt und nicht im Entrypoint.
        with migration_lock(verbindung, config.get_main_option("sqlalchemy.url")):
            vorher = MigrationContext.configure(verbindung).get_current_heads()
            ziele = set(context.get_head_revisions())
            if context.get_x_argument(as_dictionary=True).get("container_start") == "1":
                (ziel,) = ziele
                if vorher != (ziel,) and allows_schema_rollback(verbindung, vorher, ziel):
                    # Kein Upgrade und kein Stamp beim Rückfall. Die App prüft die
                    # Freigabe beim Start erneut.
                    return
            verbindung.commit()  # SELECT vor Alembics eigenem Transaktionsrahmen

            kompatibel = len(vorher) == 1

            def nach_migrationsschritt(step: MigrationInfo, heads: set[str], **_unused) -> None:
                nonlocal kompatibel
                kompatibel = (
                    kompatibel
                    and step.is_upgrade
                    and not step.is_stamp
                    and not getattr(step.up_revision.module, "n_minus_1_ausnahme", None)
                )
                if not inspect(verbindung).has_table(rollback_compatibility.name):
                    return
                # Die Freigabe und Alembics Revisionskennung werden in derselben
                # Transaktion geschrieben. Zwischenstände sind kein Rückfallziel.
                verbindung.execute(rollback_compatibility.delete())
                if kompatibel and heads == ziele and len(heads) == 1:
                    verbindung.execute(
                        rollback_compatibility.insert().values(
                            revision=next(iter(heads)), previous_revision=vorher[0]
                        )
                    )

            context.configure(
                connection=verbindung,
                target_metadata=target_metadata,
                # Pflicht für SQLite: dort gibt es kein ALTER TABLE für Constraints,
                # Alembic baut die Tabelle stattdessen neu auf.
                render_as_batch=True,
                on_version_apply=nach_migrationsschritt,
            )
            with context.begin_transaction():
                context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
