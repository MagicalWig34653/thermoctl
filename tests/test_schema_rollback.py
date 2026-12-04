"""Start the older application against a database upgraded by newer code."""

import shutil
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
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
        with engine.connect() as connection:
            connection.execute(text("SELECT interrupted FROM zone"))
        try:
            start = _alembic(url, "-x", "container_start=1", "upgrade", "head")
            assert start.returncode != 0
            assert f"Can't locate revision identified by '{FUTURE}'" in start.stderr
            with pytest.raises(SchemaMismatch, match=FUTURE):
                check_schema(engine)
        finally:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE zone DROP COLUMN interrupted"))
    finally:
        broken.unlink(missing_ok=True)
        restore = _alembic(url, "-c", str(future_config), "downgrade", "base")
        engine.dispose()
        assert restore.returncode == 0, restore.stderr
