"""The installation instructions say: copy `.env.example`, fill it in, start.

This runs exactly that: the file goes through `docker compose config` (which is
what `env_file:` does to it) and the resulting environment into `Settings()`.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from thermoctl.config import Settings

ROOT = Path(__file__).resolve().parent.parent
DATABASE_URL = "sqlite:////data/thermoctl.db"
SECRET_KEY = "k" * 48
DOCKER = shutil.which("docker")


def _compose_available() -> bool:
    if DOCKER is None:
        return False
    return subprocess.run([DOCKER, "compose", "version"], capture_output=True).returncode == 0  # noqa: S603


@pytest.mark.skipif(
    not _compose_available() and "CI" not in os.environ, reason="docker compose not installed"
)
def test_filled_in_example_file_starts_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name, value in (
        ("THERMOCTL_DATABASE_URL", DATABASE_URL),
        ("THERMOCTL_SECRET_KEY", SECRET_KEY),
    ):
        assert f"\n{name}=\n" in text, f"{name} must be an empty line to fill in"
        text = text.replace(f"\n{name}=\n", f"\n{name}={value}\n")
    (tmp_path / ".env").write_text(text, encoding="utf-8")
    (tmp_path / "compose.yml").write_text(
        "services:\n  thermoctl:\n    image: scratch\n    env_file: .env\n", encoding="utf-8"
    )
    for name in list(os.environ):
        if name.startswith("THERMOCTL_"):
            monkeypatch.delenv(name)

    config = subprocess.run(  # noqa: S603 -- fester Aufruf
        [str(DOCKER), "compose", "config", "--format", "json"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    environment = json.loads(config.stdout)["services"]["thermoctl"]["environment"]
    # Nur vor dem Start Nötiges ist aktiv -- alles andere bleibt auskommentiert, damit
    # weder ein Kommentar noch ein Leerstring als Wert ankommt.
    assert environment == {
        "THERMOCTL_DATABASE_URL": DATABASE_URL,
        "THERMOCTL_SECRET_KEY": SECRET_KEY,
    }

    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.database_url == DATABASE_URL
