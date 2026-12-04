"""Start the older application against a database upgraded by newer code."""

import shutil
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, text
from starlette.testclient import TestClient

from tests.test_migrations import _alembic
from thermoctl.app import create_app
from thermoctl.config import get_settings
from thermoctl.db.schema_state import SchemaMismatch, check_schema, database_heads

FUTURE = "fffabc123456"


def additive_migration(path: Path, head: str) -> Path:
    path.write_text(
        "import sqlalchemy as sa\n"
        "from alembic import op\n"
        f"revision = {FUTURE!r}\n"
        f"down_revision = {head!r}\n"
        "def upgrade():\n"
        "    op.add_column('zone', sa.Column('future_note', sa.String(50)))\n"
        "def downgrade():\n"
        "    op.drop_column('zone', 'future_note')\n"
    )
    return path


def _future_config(tmp_path: Path) -> Path:
    config = Path("alembic.ini")
    (head,) = ScriptDirectory.from_config(Config(str(config))).get_heads()
    scripts = tmp_path / "migrations"
    shutil.copytree("migrations", scripts)
    additive_migration(scripts / "versions" / f"{FUTURE}_add_column.py", head)
    future_config = tmp_path / config.name
    future_config.write_text(
        config.read_text().replace("script_location = migrations", f"script_location = {scripts}")
    )
    return future_config


@pytest.mark.migration
def test_older_app_starts_without_restamping_a_compatible_upgrade(
    migrations_database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    engine = create_engine(url)
    try:
        reset = _alembic(url, "downgrade", "base")
        assert reset.returncode == 0, reset.stderr
        initial = _alembic(url, "upgrade", "head")
        assert initial.returncode == 0, initial.stderr
        upgrade = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        assert database_heads(engine) == (FUTURE,)

        start = _alembic(url, "-x", "container_start=1", "upgrade", "head")
        assert start.returncode == 0, start.stderr
        manual = _alembic(url, "upgrade", "head")
        assert manual.returncode != 0
        assert f"Can't locate revision identified by '{FUTURE}'" in manual.stderr

        with monkeypatch.context() as environment:
            environment.setenv("THERMOCTL_DATABASE_URL", url)
            get_settings.cache_clear()
            with TestClient(create_app()) as client:
                assert client.get("/healthz").status_code == 200

        assert database_heads(engine) == (FUTURE,)
        with engine.connect() as connection:
            connection.execute(text("SELECT future_note FROM zone"))

        # A valid rollback record covers exactly one database head.
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO alembic_version VALUES ('another_head')"))
        try:
            with pytest.raises(SchemaMismatch, match="another_head"):
                check_schema(engine)
        finally:
            with engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM alembic_version WHERE version_num = 'another_head'")
                )

        # A manual stamp to the same revision discards the proof. Matching
        # columns and a revision identifier alone cannot authorize rollback.
        stamp = _alembic(url, "-c", str(future_config), "stamp", "--purge", "head")
        assert stamp.returncode == 0, stamp.stderr
        blocked = _alembic(url, "-x", "container_start=1", "upgrade", "head")
        assert blocked.returncode != 0
        assert f"Can't locate revision identified by '{FUTURE}'" in blocked.stderr
        with monkeypatch.context() as environment:
            environment.setenv("THERMOCTL_DATABASE_URL", url)
            get_settings.cache_clear()
            with pytest.raises(SchemaMismatch, match=FUTURE), TestClient(create_app()):
                pytest.fail("An unproven revision must not start")
    finally:
        get_settings.cache_clear()
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        engine.dispose()
        assert restore.returncode == 0, restore.stderr


def _zone_columns(engine: Engine) -> set[str]:
    return {column["name"] for column in inspect(engine).get_columns("zone")}


@pytest.mark.migration
def test_failed_upgrade_revokes_the_previous_rollback_record(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    engine = create_engine(url)
    broken = tmp_path / "migrations" / "versions" / "failed_upgrade.py"
    try:
        for args in (("downgrade", "base"), ("upgrade", "head")):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr
        upgrade = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        check_schema(engine)

        broken.write_text(
            "import sqlalchemy as sa\n"
            "from alembic import op\n"
            "revision = 'badabc123456'\n"
            f"down_revision = {FUTURE!r}\n"
            "def upgrade():\n"
            "    op.add_column('zone', sa.Column('interrupted', sa.String(50)))\n"
            "    raise RuntimeError('interrupted after DDL')\n"
        )
        failed = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert failed.returncode != 0
        assert "interrupted after DDL" in failed.stderr
        assert database_heads(engine) == (FUTURE,)
        # MariaDB behält das DDL des abgebrochenen Schritts, SQLite rollt den ganzen
        # Lauf zurück. Widerrufen sein muss die Freigabe in beiden Fällen.
        ddl_behalten = engine.dialect.name != "sqlite"
        assert ("interrupted" in _zone_columns(engine)) == ddl_behalten
        try:
            start = _alembic(url, "-x", "container_start=1", "upgrade", "head")
            assert start.returncode != 0
            assert f"Can't locate revision identified by '{FUTURE}'" in start.stderr
            with pytest.raises(SchemaMismatch, match=FUTURE):
                check_schema(engine)
        finally:
            if ddl_behalten:
                with engine.begin() as connection:
                    connection.execute(text("ALTER TABLE zone DROP COLUMN interrupted"))
    finally:
        broken.unlink(missing_ok=True)
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        engine.dispose()
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_restarting_the_newer_version_keeps_the_rollback_record(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    """The revocation before a run must not hit runs that change nothing.

    Otherwise every restart of the newer container would discard the record,
    and the rollback it was written for would fail in exactly the normal case.
    """
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    try:
        for args in (("downgrade", "base"), ("upgrade", "head")):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr
        upgrade = _alembic(url, "-c", str(future_config), "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr

        for args in (("-x", "container_start=1", "upgrade", "head"), ("upgrade", "head")):
            restart = _alembic(url, "-c", str(future_config), *args)
            assert restart.returncode == 0, restart.stderr

        start = _alembic(url, "-x", "container_start=1", "upgrade", "head")
        assert start.returncode == 0, start.stderr
        assert "Rückfall verweigert" not in start.stderr
    finally:
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_a_refused_rollback_says_why_and_what_to_do(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    engine = create_engine(url)
    try:
        for args in (("downgrade", "base"), ("upgrade", "head")):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr
        for args in (("upgrade", "head"), ("stamp", "--purge", "head")):
            result = _alembic(url, "-c", str(future_config), *args)
            assert result.returncode == 0, result.stderr

        start = _alembic(url, "-x", "container_start=1", "upgrade", "head")
        assert start.returncode != 0
        assert f"Rückfall verweigert: Die Datenbank steht auf {FUTURE}" in start.stderr
        assert "Datensicherung von vor dem Upgrade" in start.stderr
        assert f"Can't locate revision identified by '{FUTURE}'" in start.stderr
        with pytest.raises(SchemaMismatch) as refused:
            check_schema(engine)
        assert "Rückfallfreigabe" in str(refused.value)
        assert "Datensicherung von vor dem Upgrade" in str(refused.value)
    finally:
        engine.dispose()
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_container_start_with_several_heads_stops_before_any_change(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    (head,) = ScriptDirectory.from_config(Config("alembic.ini")).get_heads()
    (tmp_path / "migrations" / "versions" / "second_head.py").write_text(
        "revision = 'eeeabc123456'\n"
        f"down_revision = {head!r}\n"
        "def upgrade():\n"
        "    pass\n"
    )
    engine = create_engine(url)
    try:
        for args in (("downgrade", "base"), ("upgrade", "head")):
            result = _alembic(url, *args)
            assert result.returncode == 0, result.stderr

        start = _alembic(
            url, "-c", str(future_config), "-x", "container_start=1", "upgrade", "head"
        )
        assert start.returncode != 0
        assert "Multiple head revisions" in start.stderr
        assert database_heads(engine) == (head,)
    finally:
        engine.dispose()
        restore = _alembic(url, "downgrade", "base")
        assert restore.returncode == 0, restore.stderr


@pytest.mark.migration
def test_offline_sql_revokes_the_rollback_record_before_its_first_change(
    migrations_database_url: str, tmp_path: Path,
) -> None:
    url = migrations_database_url
    future_config = _future_config(tmp_path)
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    (head,) = scripts.get_heads()

    forward = _alembic(url, "-c", str(future_config), "upgrade", f"{head}:{FUTURE}", "--sql")
    assert forward.returncode == 0, forward.stderr
    revoke = forward.stdout.index("DELETE FROM schema_rollback_compatibility")
    assert revoke < forward.stdout.index("future_note")

    # Before the table exists, there is nothing to revoke -- and nothing may refer to it.
    before = scripts.get_revision(head).down_revision
    creating = _alembic(url, "upgrade", f"{before}:{head}", "--sql")
    assert creating.returncode == 0, creating.stderr
    assert "DELETE FROM schema_rollback_compatibility" not in creating.stdout
