import json
import sys

import uvicorn
from sqlalchemy.orm import Session

from thermoctl.config import get_settings
from thermoctl.db.engine import create_engine_from_settings
from thermoctl.domain.zones import matter_zones


def main() -> None:
    settings = get_settings()
    # Einziger Unterbefehl. Alles andere wird wie bisher ignoriert und startet den Dienst.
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
