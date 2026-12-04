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
from thermoctl.db.schema_state import database_heads

FUTURE = "fffabc123456"


def _future_config(tmp_path: Path) -> Path:
    config = Path("alembic.ini")
    (head,) = ScriptDirectory.from_config(Config(str(config))).get_heads()
    scripts = tmp_path / "migrations"
    shutil.copytree("migrations", scripts)
    (scripts / "versions" / f"{FUTURE}_add_column.py").write_text(
        "import sqlalchemy as sa\n"
        "from alembic import op\n"
        f"revision = {FUTURE!r}\n"
        f"down_revision = {head!r}\n"
        "def upgrade():\n"
        "    op.add_column('zone', sa.Column('future_note', sa.String(50)))\n"
        "def downgrade():\n"
        "    op.drop_column('zone', 'future_note')\n"
    )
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

        with monkeypatch.context() as environment:
            environment.setenv("THERMOCTL_DATABASE_URL", url)
            get_settings.cache_clear()
            with TestClient(create_app()) as client:
                assert client.get("/healthz").status_code == 200

        assert database_heads(engine) == (FUTURE,)
        with engine.connect() as connection:
            connection.execute(text("SELECT future_note FROM zone"))
    finally:
        get_settings.cache_clear()
        restore = _alembic(url, "-c", str(future_config), "downgrade", "-1")
        engine.dispose()
        assert restore.returncode == 0, restore.stderr
