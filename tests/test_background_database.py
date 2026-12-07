import asyncio
from collections.abc import Iterator
from pathlib import Path
from threading import Event, get_ident

import pytest
from sqlalchemy import Engine, create_engine, text

from thermoctl.db.background import database_worker, on_service_loop, run_database, run_sql


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Engine]:
    engine = create_engine(f"sqlite:///{tmp_path}/worker.db")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE sample (reading INTEGER)"))
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_sql_remains_serialized_while_network_work_uses_the_service_loop(
    database: Engine,
) -> None:
    service_loop = asyncio.get_running_loop()
    network_started = asyncio.Event()
    release_network = asyncio.Event()

    def insert() -> int:
        with database.begin() as connection:
            connection.execute(text("INSERT INTO sample VALUES (42)"))
        return get_ident()

    async def publish() -> None:
        assert asyncio.get_running_loop() is service_loop
        network_started.set()
        await release_network.wait()

    async def cycle() -> tuple[int, int]:
        worker = get_ident()
        await on_service_loop(publish)
        with database.connect() as connection:
            return worker, connection.execute(text("SELECT reading FROM sample")).scalar_one()

    async with database_worker():
        publication = asyncio.create_task(run_database(cycle))
        try:
            await asyncio.wait_for(network_started.wait(), timeout=5)
            mqtt_worker = await asyncio.wait_for(run_sql(insert), timeout=5)
        finally:
            release_network.set()
            cycle_worker, reading = await asyncio.wait_for(publication, timeout=5)

    assert mqtt_worker == cycle_worker != get_ident()
    assert reading == 42


@pytest.mark.anyio
async def test_cancellation_during_sql_waits_for_cleanup_and_prevents_publication(
    database: Engine,
) -> None:
    service = asyncio.get_running_loop()
    db_write_started = asyncio.Event()
    release_db = Event()
    cleaned_up = Event()
    published = False

    async def publish() -> None:
        nonlocal published
        published = True

    async def cycle() -> None:
        try:
            with database.begin() as connection:
                connection.execute(text("INSERT INTO sample VALUES (42)"))
                service.call_soon_threadsafe(db_write_started.set)
                assert release_db.wait(timeout=5)
                await on_service_loop(publish)
        finally:
            cleaned_up.set()

    async with database_worker():
        task = asyncio.create_task(run_database(cycle))
        try:
            await asyncio.wait_for(db_write_started.wait(), timeout=5)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release_db.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=5)

    assert cleaned_up.is_set()
    assert not published
    with database.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM sample")).scalar_one() == 0


@pytest.mark.anyio
async def test_display_values_after_a_report_read_in_the_worker_and_send_on_the_service_loop(
    database: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Der MQTT-Empfang läuft auf der Dienstschleife: Das Nachsenden an ein gerade
    # waches Anzeigegerät darf dort weder lesen noch aus dem Datenbank-Thread senden.
    from types import SimpleNamespace

    from sqlalchemy.orm import sessionmaker

    from thermoctl import app as app_module
    from thermoctl.services import cluster, publishing

    service = asyncio.get_running_loop()
    threads: list[int] = []
    sent: list[bool] = []

    async def publish(*args: object, **kwargs: object) -> bool:
        sent.append(asyncio.get_running_loop() is service)
        return True

    def reporting(session: object, name: str) -> int:
        threads.append(get_ident())
        return 1

    async def send(session: object, client: object, *args: object) -> int:
        await publishing.on_service_loop(publish)
        return 1

    monkeypatch.setattr(app_module, "reporting_device_id", reporting)
    monkeypatch.setattr(app_module, "send_display_values_on_report", send)
    monkeypatch.setattr(cluster, "is_leader", lambda *args, **kwargs: True)
    app = SimpleNamespace(state=SimpleNamespace(
        publisher=object(), publication_state=object(), session_factory=sessionmaker(database),
    ))

    async with database_worker():
        await app_module._send_display_values(app, "eink", "z2m", None)  # type: ignore[arg-type]

    assert threads and threads[0] != get_ident()
    assert sent == [True]
