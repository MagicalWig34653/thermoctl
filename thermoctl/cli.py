import json
import sys

import uvicorn
from sqlalchemy.orm import Session

from thermoctl.config import get_settings
from thermoctl.datenpunkt_cli import run as run_datenpunkt
from thermoctl.db.engine import create_engine_from_settings
from thermoctl.domain.zones import matter_zones


def main() -> None:
    if sys.argv[1:2] == ["datenpunkt"]:
        run_datenpunkt(sys.argv[2:])
        return
    command = sys.argv[1] if sys.argv[1:] else "-"
    if not command.startswith("-") and command not in ("serve", "matter-zones"):
        # Never fall through to the service: after a slot rollback an unknown
        # subcommand would start the heating on the database that was to be replaced.
        # Options and `serve` keep starting it, as they always have.
        print(f"Unbekannter Befehl: {sys.argv[1]}", file=sys.stderr)
        raise SystemExit(2)
    settings = get_settings()
    if sys.argv[1:] == ["matter-zones"]:
        engine = create_engine_from_settings(settings)
        try:
            with Session(engine) as session:
                print(json.dumps(matter_zones(session)))
        finally:
            engine.dispose()
        return
    uvicorn.run(
        "thermoctl.app:create_app",
        factory=True,
        host=settings.bind_host,
        port=settings.bind_port,
        log_config=None,
    )
