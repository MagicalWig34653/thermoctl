"""Watchdog contract (docs/datenpunkt.md): an unreachable MariaDB ends with exit code 1.

End to end through the real CLI process; needs no MariaDB server.
"""

import os
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_CLI = ("-c", "from thermoctl.cli import main; main()", "datenpunkt")
# `database_lock` is the only first contact of `wiederherstellen --grund db-beschaedigt`.
_LOCK = (
    "-c",
    "import os\n"
    "from sqlalchemy.engine import make_url\n"
    "from thermoctl.db.datenpunkt_db import database_lock\n"
    "with database_lock(make_url(os.environ['THERMOCTL_DATABASE_URL'])): pass\n",
)


@pytest.fixture(params=["refused", "silent"])
def environment(request: pytest.FixtureRequest) -> Iterator[dict[str, str]]:
    """`refused`: nothing listens. `silent`: TCP connects, the server never answers."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        if request.param == "silent":
            server.listen(8)
        yield {
            **os.environ,
            "THERMOCTL_DATABASE_URL": (
                f"mysql+pymysql://user:pw@127.0.0.1:{server.getsockname()[1]}/thermoctl"
            ),
            "THERMOCTL_SECRET_KEY": "k" * 64,
            "THERMOCTL_MQTT_HOST": "",
        }


def _python(environment: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    # The timeout is the assertion against a hang.
    return subprocess.run(  # noqa: S603 - own interpreter, fixed arguments
        [sys.executable, *args], cwd=_REPO, env=environment,
        capture_output=True, text=True, timeout=40, check=False,
    )


@pytest.mark.parametrize("command", [("kopplung", "freigeben"), ("erstellen",)])
def test_unreachable_mariadb_ends_with_exit_code_1(tmp_path, environment, command):
    store = tmp_path / "store"
    store.mkdir(mode=0o700)
    (store / "kopplung.gesperrt").write_text("geschlossen\n")
    (store / "update-fenster.json").write_text("{}")

    result = _python(environment, *_CLI, "--ablage", str(store), *command)

    assert result.returncode == 1
    assert "OperationalError" in result.stderr
    assert "pw@" not in result.stderr
    assert result.stdout == ""
    # `freigeben` lifts the pairing lock first; the window stays until a repeat succeeds.
    assert (store / "kopplung.gesperrt").exists() == (command == ("erstellen",))
    assert (store / "update-fenster.json").exists()


def test_the_restore_lock_does_not_wait_for_an_unreachable_server(environment):
    result = _python(environment, *_LOCK)

    assert result.returncode == 1
    assert "OperationalError" in result.stderr
