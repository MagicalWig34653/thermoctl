"""Hard kill under write load: the gateway profile keeps SQLite consistent.

A writer process is killed with SIGKILL in the middle of its writes, again and
again, against the same file. Afterwards `integrity_check` must be clean, every
transaction the writer reported as committed must be there, and none may be
there only in part. SIGKILL is the software half of a power cut: it tests
SQLite's recovery from an interrupted transaction (WAL replay, hot journal).
Whether the eMMC honours `fsync` on a real power cut is a hardware question;
that part stays the acceptance test on the device (at least 50 interruptions,
docs/konzept-gateway-updates.md).
"""

import os
import random
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import thermoctl

ROUNDS = 20
ROWS_PER_TRANSACTION = 5

_WRITER = """
import sys
from sqlalchemy import text
from thermoctl.config import Settings
from thermoctl.db.engine import create_engine_from_settings

engine = create_engine_from_settings(Settings(database_url=sys.argv[1]))
with engine.connect() as connection:
    connection.execute(text(
        "CREATE TABLE IF NOT EXISTS load (batch INTEGER, row INTEGER, payload BLOB, "
        "PRIMARY KEY (batch, row))"
    ))
    connection.commit()
    batch = connection.execute(text("SELECT COALESCE(MAX(batch), 0) FROM load")).scalar_one()
    print("ready", flush=True)
    while True:
        batch += 1
        connection.execute(
            text("INSERT INTO load (batch, row, payload) VALUES (:batch, :row, :payload)"),
            [
                {"batch": batch, "row": row, "payload": bytes([batch % 256]) * 3000}
                for row in range(ROWS)
            ],
        )
        connection.commit()
        print(batch, flush=True)
""".replace("ROWS", str(ROWS_PER_TRANSACTION))


def test_killed_writers_leave_a_consistent_database(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    env = {
        **os.environ,
        "PYTHONPATH": str(Path(thermoctl.__file__).parents[1]),
        "THERMOCTL_SECRET_KEY": "s" * 32,
    }
    acknowledged: set[int] = set()
    chance = random.Random(4242)  # noqa: S311 -- reproducible kill points
    for _ in range(ROUNDS):
        writer = subprocess.Popen(  # noqa: S603 -- fixed interpreter and script
            [sys.executable, "-c", _WRITER, f"sqlite:///{database}"],
            stdout=subprocess.PIPE, text=True, cwd=tmp_path, env=env,
        )
        assert writer.stdout is not None
        try:
            assert writer.stdout.readline() == "ready\n"
            # Kill after a varying number of commits, while the next one is in flight.
            for _ in range(chance.randint(1, 40)):
                acknowledged.add(int(writer.stdout.readline()))
        finally:
            writer.send_signal(signal.SIGKILL)
            writer.wait()
        # Lines already written before the kill were committed as well.
        acknowledged.update(int(line) for line in writer.stdout.read().split())
        writer.stdout.close()

    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        batches = dict(conn.execute("SELECT batch, COUNT(*) FROM load GROUP BY batch").fetchall())
        damaged = [
            batch for batch, payload in conn.execute("SELECT batch, payload FROM load")
            if payload != bytes([batch % 256]) * 3000
        ]
    assert acknowledged <= batches.keys()
    assert set(batches.values()) == {ROWS_PER_TRANSACTION}
    assert damaged == []
    assert len(acknowledged) > ROUNDS
