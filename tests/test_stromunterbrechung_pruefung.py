"""Das Werkzeug fuer den Stromunterbrechungstest am Gateway (Karte 4CAA4342).

Am Geraet wird der Strom gezogen; hier wird SIGKILL als Ersatz benutzt, damit das Werkzeug selbst
belegt ist, bevor es am Muster laeuft. Entscheidend: Es muss einen Befund *erkennen* (fehlende
bestaetigte Zeile, halber Stapel, falsches `synchronous`), nicht nur "ok" sagen.
"""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

import thermoctl
from tools import stromunterbrechung_pruefung as probe


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(Path(thermoctl.__file__).parents[1])}


def _write_and_kill(database: Path, commits: int) -> None:
    """Start the writer as its own process and kill it after at least `commits` commits."""
    ledger = probe.ledger_path(database)
    writer = subprocess.Popen(  # noqa: S603 -- fixed interpreter and script
        [
            sys.executable,
            "-m",
            "tools.stromunterbrechung_pruefung",
            "schreiben",
            "--datenbank",
            str(database),
        ],
        cwd=Path(thermoctl.__file__).parents[1],
        env=_env(),
        stdout=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if ledger.exists() and len(ledger.read_text().split()) >= commits:
                break
            time.sleep(0.01)
        else:  # pragma: no cover -- only if the writer never starts
            pytest.fail("Der Schreiber hat nichts bestaetigt.")
    finally:
        writer.send_signal(signal.SIGKILL)
        writer.wait()


def test_killed_writer_rounds_are_recorded_and_pass(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    for expected_round in (1, 2, 3):
        _write_and_kill(database, commits=expected_round * 4)
        result = probe.pruefen(database)
        assert result["runde"] == expected_round
        assert result["befund"] == []
        assert result["synchronous"] == "FULL"
        assert result["journal_mode"] == "wal"
        assert result["integrity_check"] == "ok"
        assert result["bestaetigt"] >= expected_round * 4
    protocol = [json.loads(line) for line in probe.protocol_path(database).read_text().splitlines()]
    assert [entry["runde"] for entry in protocol] == [1, 2, 3]


def test_a_batch_the_ledger_confirmed_but_the_database_lost_is_a_finding(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=5)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("DELETE FROM load WHERE batch = 3")
        conn.commit()
    result = probe.pruefen(database)
    assert any("Stapel 3" in finding and "fehlt" in finding for finding in result["befund"])


def test_a_half_written_batch_is_a_finding(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=5)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("DELETE FROM load WHERE batch = 5 AND row = 0")
        conn.commit()
    result = probe.pruefen(database)
    assert any(
        "Stapel 5" in finding and "unvollstaendig" in finding for finding in result["befund"]
    )


def test_a_damaged_payload_is_a_finding(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=3)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("UPDATE load SET payload = zeroblob(3000) WHERE batch = 2 AND row = 1")
        conn.commit()
    result = probe.pruefen(database)
    assert any("Stapel 2" in finding and "beschaedigt" in finding for finding in result["befund"])


def test_a_connection_without_the_gateway_profile_is_a_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If `synchronous` is not FULL on the device, the whole test proves nothing."""
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=2)
    monkeypatch.setattr(
        "thermoctl.db.engine.SQLITE_PROFILE", ("journal_mode=WAL", "synchronous=NORMAL")
    )
    result = probe.pruefen(database)
    assert result["synchronous"] == "NORMAL"
    assert any("synchronous" in finding for finding in result["befund"])


def test_a_missing_database_is_a_finding_not_a_crash(tmp_path: Path) -> None:
    database = tmp_path / "gibt-es-nicht.sqlite"
    result = probe.pruefen(database)
    assert any("Datenbank" in finding for finding in result["befund"])
    assert not database.exists(), "Die Pruefung darf keine leere Datenbank anlegen."


def test_report_needs_fifty_clean_rounds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=2)
    for _ in range(3):
        probe.pruefen(database)
    assert probe.main(["bericht", "--datenbank", str(database)]) == 1
    assert "3 von 50" in capsys.readouterr().out

    protocol = probe.protocol_path(database)
    with protocol.open("a") as handle:
        for number in range(4, 51):
            handle.write(json.dumps({"runde": number, "befund": []}) + "\n")
    assert probe.main(["bericht", "--datenbank", str(database)]) == 0
    assert "bestanden" in capsys.readouterr().out

    with protocol.open("a") as handle:
        handle.write(json.dumps({"runde": 51, "befund": ["Stapel 9 fehlt"]}) + "\n")
    assert probe.main(["bericht", "--datenbank", str(database)]) == 1
    assert "Befund" in capsys.readouterr().out


def test_pruefen_exit_code_follows_the_findings(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=2)
    assert probe.main(["pruefen", "--datenbank", str(database)]) == 0
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("DELETE FROM load WHERE batch = 1")
        conn.commit()
    assert probe.main(["pruefen", "--datenbank", str(database)]) == 1


def test_a_ledger_line_torn_by_the_power_cut_is_no_evidence_and_does_not_poison_the_next_number(
    tmp_path: Path,
) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=3)
    ledger = probe.ledger_path(database)
    with ledger.open("ab") as handle:
        handle.write(b"99")  # torn: no newline, batch 99 never existed
    assert probe.pruefen(database)["befund"] == []

    probe.schreiben(database, max_batches=1)  # next start closes the torn line first
    assert ledger.read_text().split() == ["1", "2", "3", "99", "4"]
    result = probe.pruefen(database)
    assert any("Stapel 99 fehlt" in finding for finding in result["befund"])
