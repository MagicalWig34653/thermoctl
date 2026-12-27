from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from thermoctl.config import get_settings


def test_an_address_with_a_percent_sign_reaches_the_migrations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", f"sqlite:///{tmp_path}/a%40b.db")
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", "k" * 32)
    get_settings.cache_clear()
    try:
        command.current(Config("alembic.ini"))
    finally:
        get_settings.cache_clear()
    assert (tmp_path / "a%40b.db").exists()
