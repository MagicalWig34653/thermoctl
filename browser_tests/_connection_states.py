"""Eine Instanz, in der „Verbindungen“ die drei farbigen Zustände zugleich zeigt."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import select

from browser_tests.live_server import LiveServer, _live_server
from thermoctl.db.models.identity import User
from thermoctl.domain.credentials.tokens import issue_token


@contextmanager
def state_server(storage: Path) -> Iterator[LiveServer]:
    (storage / "last-error.json").write_text(
        json.dumps({"message": "Port 5540 ist schon belegt."}), encoding="utf-8"
    )
    generator = _live_server(
        "",
        extra_env={
            "THERMOCTL_MQTT_ENABLED": "true",
            "THERMOCTL_MATTER_BRIDGE": "on",
            "THERMOCTL_MATTER_BRIDGE_STORAGE_DIR": str(storage),
        },
    )
    server = next(generator)
    try:
        with server.session() as session:
            # Die Einrichtung antwortet, bevor der Commit sichtbar ist: kurz warten.
            for _ in range(50):
                admin = session.scalar(select(User))
                if admin is not None:
                    break
                session.rollback()
                time.sleep(0.1)
            assert admin is not None
            issue_token(session, admin, "Demo-Auswertung", [("zone.read", None)], None)
            session.commit()
        yield server
    finally:
        next(generator, None)
