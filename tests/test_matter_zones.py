import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from thermoctl.db.models.lookup import OperatingMode
from thermoctl.db.models.zone import Zone


def _seed_zones(session: Session) -> None:
    mode = OperatingMode(code="auto", label="Automatik")
    session.add(mode)
    session.flush()
    session.add_all([
        Zone(id=7, name="upper", display_name="\t Küche\x7f ", operating_mode_id=mode.id),
        Zone(id=5, name="long", display_name="é" * 15 + "🔥", operating_mode_id=mode.id),
        Zone(id=3, name="blank", display_name=" \n\x85  ", operating_mode_id=mode.id),
    ])
    session.flush()


def test_matter_zone_names_are_sorted_sanitised_and_limited_by_utf8_bytes(session: Session) -> None:
    from thermoctl.domain.zones import matter_zones

    _seed_zones(session)
    assert matter_zones(session) == [
        {"id": 3, "name": "Zone 3"},
        {"id": 5, "name": "é" * 15},
        {"id": 7, "name": "Küche"},
    ]


def test_matter_zones_cli_reads_the_configured_database_and_prints_only_json(
    tmp_path: Path,
) -> None:
    url = f"sqlite:///{tmp_path / 'matter.db'}"
    engine = create_engine(url)
    OperatingMode.__table__.create(engine)
    Zone.__table__.create(engine)
    with Session(engine) as session:
        _seed_zones(session)
        session.commit()
    engine.dispose()

    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", "from thermoctl.cli import main; main()", "matter-zones"],
        env={
            "THERMOCTL_DATABASE_URL": url,
            "THERMOCTL_SECRET_KEY": "t" * 32,
            "THERMOCTL_ENV_FILE": "",
            # Ein Rückfall auf den Web-Start darf nur einen lokalen Test-Port öffnen.
            "THERMOCTL_BIND_HOST": "127.0.0.1",
            "THERMOCTL_BIND_PORT": "0",
        },
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert json.loads(result.stdout) == [
        {"id": 3, "name": "Zone 3"},
        {"id": 5, "name": "é" * 15},
        {"id": 7, "name": "Küche"},
    ]
    assert result.stderr == ""


def test_matter_zones_subcommand_prints_json_and_starts_no_web_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from thermoctl.cli import main
    from thermoctl.config import get_settings

    url = f"sqlite:///{tmp_path / 'matter.db'}"
    engine = create_engine(url)
    OperatingMode.__table__.create(engine)
    Zone.__table__.create(engine)
    with Session(engine) as session:
        _seed_zones(session)
        session.commit()
    engine.dispose()
    monkeypatch.setenv("THERMOCTL_DATABASE_URL", url)
    monkeypatch.setenv("THERMOCTL_SECRET_KEY", "t" * 32)
    monkeypatch.setattr("sys.argv", ["thermoctl", "matter-zones"])

    get_settings.cache_clear()
    try:
        with patch("uvicorn.run") as started:
            main()
    finally:
        get_settings.cache_clear()

    started.assert_not_called()
    assert [zone["id"] for zone in json.loads(capsys.readouterr().out)] == [3, 5, 7]
