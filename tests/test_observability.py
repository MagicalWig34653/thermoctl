import asyncio
import logging
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import QueuePool

from thermoctl.config import Settings
from thermoctl.db.engine import create_engine_from_settings
from thermoctl.observability import SLOW_REQUEST_MS, monitor_loop_lag


@pytest.fixture(autouse=True)
def _runner_load_is_not_a_slow_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """Over one second the line is called "Langsame Anfrage"; a loaded CI runner gets there."""
    monkeypatch.setattr("thermoctl.observability.SLOW_REQUEST_MS", 3_600_000)


def _records(caplog: pytest.LogCaptureFixture, message: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == message]


def test_request_logs_duration_and_route_template_without_query(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="thermoctl.observability"):
        client.get("/healthz?secret=abc")
    (record,) = _records(caplog, "Anfrage")
    assert record.path == "/healthz"  # type: ignore[attr-defined]
    assert record.status == 200  # type: ignore[attr-defined]
    assert isinstance(record.dauer_ms, int)  # type: ignore[attr-defined]
    assert "abc" not in str(record.__dict__)


def test_kiosk_token_never_reaches_the_log(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="thermoctl.observability"):
        client.get("/kiosk/geheimes-token-123", follow_redirects=False)
    (record,) = _records(caplog, "Anfrage")
    assert record.path == "/kiosk/{plaintext}"  # type: ignore[attr-defined]
    assert "geheimes-token-123" not in str(record.__dict__)


def test_unrouted_path_is_cut_to_first_segment(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="thermoctl.observability"):
        client.get("/zufall/token-xyz")
    (record,) = _records(caplog, "Anfrage")
    assert record.path == "/zufall"  # type: ignore[attr-defined]


def test_slow_request_is_a_warning(
    client: TestClient, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("thermoctl.observability.SLOW_REQUEST_MS", -1)
    with caplog.at_level(logging.INFO, logger="thermoctl.observability"):
        client.get("/healthz")
    (record,) = _records(caplog, "Langsame Anfrage")
    assert record.levelno == logging.WARNING
    assert SLOW_REQUEST_MS == 1000


def _run_monitor(block_s: float, threshold: float) -> None:
    async def scenario() -> None:
        task = asyncio.create_task(monitor_loop_lag(None, interval=0.01, threshold=threshold))
        await asyncio.sleep(0.03)
        time.sleep(block_s)  # blockiert die Schleife absichtlich
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_loop_monitor_reports_artificial_block(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="thermoctl.observability"):
        _run_monitor(0.2, 0.05)
    records = _records(caplog, "Ereignisschleife blockiert")
    assert records
    assert records[0].verzoegerung_ms >= 100  # type: ignore[attr-defined]


def test_loop_monitor_is_silent_without_block(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="thermoctl.observability"):
        _run_monitor(0.0, 0.5)
    assert not _records(caplog, "Ereignisschleife blockiert")


def test_pool_values_are_fixed_on_server_databases(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real engine (lazy, no server needed); the former variables no longer do anything."""
    for name in ("DB_POOL_SIZE", "DB_MAX_OVERFLOW", "DB_POOL_TIMEOUT", "DB_POOL_RECYCLE"):
        monkeypatch.setenv(f"THERMOCTL_{name}", "7")
    settings = Settings(
        _env_file=None,
        database_url="mysql+pymysql://u:p@localhost/db",
        secret_key="t" * 32,
    )
    pool = create_engine_from_settings(settings).pool
    assert isinstance(pool, QueuePool)
    assert (pool.size(), pool._max_overflow) == (10, 20)
    assert (pool.timeout(), pool._recycle) == (30, 1800)


def test_pool_settings_are_not_passed_to_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}
    real = create_engine

    def spy(url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return real(url, **kwargs)

    monkeypatch.setattr("thermoctl.db.engine.create_engine", spy)
    settings = Settings(_env_file=None, database_url="sqlite://", secret_key="t" * 32)
    create_engine_from_settings(settings)
    assert "pool_size" not in captured
