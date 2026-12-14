"""Stromunterbrechungstest fuer das Gateway: Schreiblast, Pruefung, Bericht.

Gehoert zur Abnahme am Muster (docs/stromunterbrechung-abnahme.md, Karte 4CAA4342, nach Spike
BAC55EB3). Das Werkzeug zieht den Strom nicht selbst; es belegt, was nach jedem Stromzug in der
Datenbank steht.

Ablauf je Runde: `schreiben` laeuft, jemand zieht den Strom, das Geraet startet, `pruefen`
laeuft einmal. `bericht` zaehlt die Runden (bestanden ab 50 ohne Befund).

Gemeinsamer Nenner: Nach jedem Commit schreibt der Schreiber die Stapelnummer in eine eigene
Datei und zwingt sie mit `fsync` auf den Speicher. Damit gilt nach dem Stromzug: Jede Nummer in
dieser Datei war fuer SQLite schon bestaetigt, also muss der ganze Stapel in der Datenbank
stehen. Ein Stapel in der Datenbank ohne Nummer ist erlaubt (Strom weg zwischen Commit und
Eintrag); ein halber Stapel nie.

Verbindung zur Datenbank immer ueber `create_engine_from_settings` -- also mit dem
festgeschriebenen Profil der Anwendung (`SQLITE_PROFILE`). Pruefen liest `synchronous` und
`journal_mode` von der echten Verbindung zurueck; steht dort nicht FULL, beweist der Lauf nichts.

Aufruf im Container (das Werkzeug ist nicht Teil des Abbilds, die Datei wird hineinkopiert):
    python stromunterbrechung_pruefung.py schreiben --datenbank /pfad/stromprobe.sqlite
    python stromunterbrechung_pruefung.py pruefen   --datenbank /pfad/stromprobe.sqlite
    python stromunterbrechung_pruefung.py bericht   --datenbank /pfad/stromprobe.sqlite
Eine eigene Datenbankdatei verwenden, nie die der Anlage.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from thermoctl.config import Settings
from thermoctl.db.engine import create_engine_from_settings

REQUIRED_ROUNDS = 50
ROWS_PER_BATCH = 5
PAYLOAD_BYTES = 3000  # dreissig bis vierzig Seiten je Commit, damit WAL und Checkpoint arbeiten
_SYNCHRONOUS = {0: "OFF", 1: "NORMAL", 2: "FULL", 3: "EXTRA"}


def ledger_path(database: Path) -> Path:
    return database.with_name(database.name + ".stromprobe-ledger")


def protocol_path(database: Path) -> Path:
    return database.with_name(database.name + ".stromprobe-protokoll.jsonl")


def _engine(database: Path) -> Any:
    # Der Schluessel wird nicht benutzt; Settings verlangt aber einen. Zufaellig, nie gespeichert.
    return create_engine_from_settings(
        Settings(database_url=f"sqlite:///{database}", secret_key=secrets.token_hex(16))
    )


def _payload(batch: int) -> bytes:
    return bytes([batch % 256]) * PAYLOAD_BYTES


def _append_durably(path: Path, data: str) -> None:
    created = not path.exists()
    with path.open("ab") as handle:
        handle.write(data.encode())
        handle.flush()
        os.fsync(handle.fileno())
    if created:  # the new directory entry has to survive the power cut as well
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def _confirmed_batches(ledger: Path) -> set[int]:
    """Batch numbers from complete lines only; a line torn by the power cut is not evidence."""
    if not ledger.exists():
        return set()
    content = ledger.read_bytes().decode(errors="replace")
    complete = content[: content.rfind("\n") + 1]
    return {int(line) for line in complete.split() if line.isdigit()}


def schreiben(database: Path, max_batches: int | None = None) -> None:
    """Write numbered batches in separate transactions until killed (or `max_batches`)."""
    ledger = ledger_path(database)
    if ledger.exists() and not ledger.read_bytes().endswith(b"\n") and ledger.stat().st_size:
        # Tail torn by the last power cut: close the line so the next number stays its own.
        _append_durably(ledger, "\n")
    engine = _engine(database)
    try:
        with engine.connect() as connection:
            connection.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS load (batch INTEGER, row INTEGER, "
                    "payload BLOB, PRIMARY KEY (batch, row))"
                )
            )
            connection.commit()
            batch = connection.execute(
                text("SELECT COALESCE(MAX(batch), 0) FROM load")
            ).scalar_one()
            written = 0
            while max_batches is None or written < max_batches:
                batch += 1
                connection.execute(
                    text("INSERT INTO load (batch, row, payload) VALUES (:batch, :row, :payload)"),
                    [
                        {"batch": batch, "row": row, "payload": _payload(batch)}
                        for row in range(ROWS_PER_BATCH)
                    ],
                )
                connection.commit()
                _append_durably(ledger, f"{batch}\n")
                written += 1
    finally:
        engine.dispose()


def _check(database: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "synchronous": None,
        "journal_mode": None,
        "integrity_check": None,
        "bestaetigt": 0,
        "befund": [],
    }
    findings: list[str] = result["befund"]
    confirmed = _confirmed_batches(ledger_path(database))
    result["bestaetigt"] = len(confirmed)
    if not database.exists():
        findings.append(f"Datenbank fehlt: {database}")
        return result
    engine = _engine(database)
    try:
        with engine.connect() as connection:
            result["synchronous"] = _SYNCHRONOUS.get(
                connection.execute(text("PRAGMA synchronous")).scalar_one(), "?"
            )
            result["journal_mode"] = connection.execute(text("PRAGMA journal_mode")).scalar_one()
            result["integrity_check"] = "; ".join(
                row[0] for row in connection.execute(text("PRAGMA integrity_check"))
            )
            counts = dict(
                connection.execute(text("SELECT batch, COUNT(*) FROM load GROUP BY batch")).all()
            )
            damaged = {
                batch
                for batch, payload in connection.execute(text("SELECT batch, payload FROM load"))
                if payload != _payload(batch)
            }
    except SQLAlchemyError as error:
        findings.append(f"Datenbank nicht lesbar oder ohne Lasttabelle: {type(error).__name__}")
        return result
    finally:
        engine.dispose()

    if result["synchronous"] != "FULL":
        findings.append(f"synchronous ist {result['synchronous']}, erwartet FULL")
    if result["journal_mode"] != "wal":
        findings.append(f"journal_mode ist {result['journal_mode']}, erwartet wal")
    if result["integrity_check"] != "ok":
        findings.append(f"integrity_check: {result['integrity_check']}")
    findings.extend(
        f"Stapel {batch} fehlt, war aber bestaetigt" for batch in sorted(confirmed - counts.keys())
    )
    findings.extend(
        f"Stapel {batch} unvollstaendig ({count} von {ROWS_PER_BATCH} Zeilen)"
        for batch, count in sorted(counts.items())
        if count != ROWS_PER_BATCH
    )
    findings.extend(f"Stapel {batch} beschaedigt (Inhalt weicht ab)" for batch in sorted(damaged))
    return result


def pruefen(database: Path) -> dict[str, Any]:
    """Check once after a restart, append the result to the protocol, return it."""
    result = _check(database)
    protocol = protocol_path(database)
    rounds = len(protocol.read_text().splitlines()) if protocol.exists() else 0
    record = {
        "runde": rounds + 1,
        "zeit": datetime.now(UTC).isoformat(timespec="seconds"),
        **result,
    }
    _append_durably(protocol, json.dumps(record, ensure_ascii=False) + "\n")
    return record


def bericht(database: Path) -> int:
    protocol = protocol_path(database)
    records = (
        [json.loads(line) for line in protocol.read_text().splitlines()]
        if protocol.exists()
        else []
    )
    bad = [record for record in records if record.get("befund")]
    print(f"{len(records)} von {REQUIRED_ROUNDS} Runden geprüft, {len(bad)} mit Befund")
    for record in bad:
        print(f"  Runde {record['runde']}: " + "; ".join(record["befund"]))
    if bad:
        print(
            "Befund: nicht bestanden. Das Modul ersetzen, nicht die Datenbank "
            "(docs/stromunterbrechung-abnahme.md)."
        )
        return 1
    if len(records) < REQUIRED_ROUNDS:
        print(f"Noch nicht bestanden: es fehlen {REQUIRED_ROUNDS - len(records)} Runden.")
        return 1
    print("bestanden")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("befehl", choices=("schreiben", "pruefen", "bericht"))
    parser.add_argument("--datenbank", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.befehl == "schreiben":
        schreiben(args.datenbank)
        return 0  # pragma: no cover -- runs until killed
    if args.befehl == "pruefen":
        record = pruefen(args.datenbank)
        print(json.dumps(record, ensure_ascii=False, indent=2))
        return 1 if record["befund"] else 0
    return bericht(args.datenbank)


if __name__ == "__main__":
    sys.exit(main())
