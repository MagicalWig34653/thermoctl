"""Das Werkzeug fuer den Stromunterbrechungstest am Gateway (Karte 4CAA4342).

Am Geraet wird der Strom gezogen; hier wird SIGKILL als Ersatz benutzt, damit das Werkzeug selbst
belegt ist, bevor es am Muster laeuft. Entscheidend: Es muss einen Befund *erkennen* (fehlende
bestaetigte Zeile, halber Stapel, falsches `synchronous`, Runde ohne Fortschritt), nicht nur
"ok" sagen.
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


def _confirmed(database: Path) -> int:
    ledger = probe.ledger_path(database)
    return len(ledger.read_text().split()) if ledger.exists() else 0


def _write_and_kill(database: Path, more_commits: int) -> None:
    """Start the writer as its own process and kill it once it confirmed `more_commits` more."""
    target = _confirmed(database) + more_commits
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
        while _confirmed(database) < target:
            if time.monotonic() > deadline:  # pragma: no cover -- only if the writer never starts
                pytest.fail("Der Schreiber hat nichts bestaetigt.")
            time.sleep(0.01)
    finally:
        writer.send_signal(signal.SIGKILL)
        writer.wait()


def test_killed_writer_rounds_are_recorded_and_pass(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    for expected_round in (1, 2, 3):
        _write_and_kill(database, more_commits=4)
        result = probe.pruefen(database)
        assert result["runde"] == expected_round
        assert result["befund"] == []
        assert result["gueltig"] is True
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


def test_rows_swapped_between_batches_with_the_same_remainder_are_a_finding(
    tmp_path: Path,
) -> None:
    """The content names its own batch and row, not only `batch % 256`."""
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=2)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute(
            "UPDATE load SET payload = (SELECT payload FROM load WHERE batch = 1 AND row = 1) "
            "WHERE batch = 1 AND row = 0"
        )
        conn.commit()
    result = probe.pruefen(database)
    assert any("Stapel 1" in finding and "beschaedigt" in finding for finding in result["befund"])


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


def test_a_journal_mode_other_than_wal_is_a_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=2)
    monkeypatch.setattr(
        "thermoctl.db.engine.SQLITE_PROFILE", ("journal_mode=DELETE", "synchronous=FULL")
    )
    result = probe.pruefen(database)
    assert result["journal_mode"] == "delete"
    assert any("journal_mode" in finding for finding in result["befund"])


def test_a_damaged_database_file_is_a_finding_not_a_crash(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=40)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    with database.open("r+b") as handle:  # overwrite the middle of the file
        handle.seek(database.stat().st_size // 2)
        handle.write(b"\xff" * 8192)
    result = probe.pruefen(database)
    assert result["befund"], "ein zerstoerter Mittelteil muss auffallen"


def test_a_missing_database_is_a_finding_not_a_crash(tmp_path: Path) -> None:
    database = tmp_path / "gibt-es-nicht.sqlite"
    result = probe.pruefen(database)
    assert any("Datenbank" in finding for finding in result["befund"])
    assert not database.exists(), "Die Pruefung darf keine leere Datenbank anlegen."


def test_a_round_without_new_confirmed_batches_does_not_count(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Calling `pruefen` fifty times without a power cut must not read as a pass."""
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=3)
    assert probe.pruefen(database)["gueltig"] is True
    again = probe.pruefen(database)
    assert again["gueltig"] is False
    assert again["befund"] == []
    assert probe.main(["pruefen", "--datenbank", str(database)]) == 2

    assert probe.main(["bericht", "--datenbank", str(database)]) == 1
    output = capsys.readouterr().out
    assert "1 von 50" in output
    assert "ohne neue bestätigte Stapel" in output


def test_a_filled_table_without_a_ledger_does_not_count(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=3)
    probe.ledger_path(database).unlink()
    result = probe.pruefen(database)
    assert result["gueltig"] is False


def test_a_database_behind_the_external_witness_is_a_finding(tmp_path: Path) -> None:
    """A module that acknowledges fsync without storing loses the ledger and the database alike;
    only a witness outside the device (console, host) can see that."""
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=3)
    assert probe.pruefen(database, external_highest=3)["befund"] == []
    result = probe.pruefen(database, external_highest=7)
    assert any("Stapel 7" in finding for finding in result["befund"])
    assert (
        probe.main(["pruefen", "--datenbank", str(database), "--extern-hoechster-stapel", "9"]) == 1
    )


def test_a_ledger_line_torn_by_the_power_cut_keeps_the_next_number_apart(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=3)
    ledger = probe.ledger_path(database)
    with ledger.open("ab") as handle:
        handle.write(b"1")  # torn tail without newline: not evidence
    assert probe.pruefen(database)["befund"] == []

    probe.schreiben(database, max_batches=1)
    assert ledger.read_text().split() == ["1", "2", "3", "1", "4"]
    assert probe.pruefen(database)["befund"] == []


def test_a_ledger_tail_of_zero_bytes_is_ignored(tmp_path: Path) -> None:
    """After a power cut the file system may leave zero bytes at the end of the file."""
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=3)
    with probe.ledger_path(database).open("ab") as handle:
        handle.write(b"\x00" * 16)
    result = probe.pruefen(database)
    assert result["befund"] == []
    assert result["bestaetigt"] == 3


def test_report_needs_fifty_clean_rounds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "thermoctl.sqlite"
    for _ in range(3):
        probe.schreiben(database, max_batches=1)
        assert probe.pruefen(database)["gueltig"] is True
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


def test_report_survives_a_protocol_line_torn_by_the_power_cut(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=2)
    probe.pruefen(database)
    with probe.protocol_path(database).open("ab") as handle:
        handle.write(b'{"runde": 2, "bef')  # power cut while the protocol was written
    assert probe.main(["bericht", "--datenbank", str(database)]) == 1
    assert "abgerissene Protokollzeile" in capsys.readouterr().out

    probe.schreiben(database, max_batches=1)
    again = probe.pruefen(database)  # appends on its own line, numbering stays intact
    assert again["runde"] == 2
    assert again["gueltig"] is True


def test_pruefen_exit_code_follows_the_findings(tmp_path: Path) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=2)
    assert probe.main(["pruefen", "--datenbank", str(database)]) == 0
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("DELETE FROM load WHERE batch = 1")
        conn.commit()
    assert probe.main(["pruefen", "--datenbank", str(database)]) == 1


def test_writer_reports_each_confirmed_batch_for_the_witness_outside_the_device(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "thermoctl.sqlite"
    probe.schreiben(database, max_batches=3)
    assert capsys.readouterr().out.split() == ["1", "2", "3"]
