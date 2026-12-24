"""One REST request sequence against the real app, with the database effect of each call."""

import sys
from contextlib import ExitStack
from datetime import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from common import case, case_file, plain
from database import clean_environment, empty_database
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from tests import helpers
from thermoctl.app import create_app
from thermoctl.db.base import Base
from thermoctl.db.models.override import ZoneOverride
from thermoctl.db.models.state import ZoneState
from thermoctl.db.models.zone import Zone, ZoneSetpoint
from thermoctl.domain.credentials.tokens import issue_token

NOW = datetime(2026, 1, 14, 6, 0)
TABLES = (Zone, ZoneSetpoint, ZoneOverride)
# Wall-clock columns are not part of the contract.
SKIPPED = ("created_at", "updated_at")


def _rows(session: Session) -> dict[str, list[dict[str, Any]]]:
    session.expire_all()
    return {
        model.__tablename__: [
            plain({c.key: getattr(row, c.key) for c in model.__table__.columns
                   if c.key not in SKIPPED})
            for row in session.scalars(
                select(model).order_by(*model.__table__.primary_key.columns))
        ]
        for model in TABLES
    }


def _without_secrets(body: Any) -> Any:
    """The token prefix is random per run and part of a credential."""
    if isinstance(body, dict) and "prefix" in body:
        return {**body, "prefix": "<random>"}
    return body


def _seed(session: Session) -> dict[str, str]:
    """Zones 1 and 2, plus three tokens; returns label -> plaintext (never recorded)."""
    helpers.create_settings(session)
    for code in ("web", "api", "system"):
        helpers.source(session, code)
    helpers.create_zone(session, "living")
    office = helpers.create_zone(session, "office")
    session.add(ZoneState(zone_id=office.id, temperature_c=Decimal("19.50"), measured_at=NOW,
                          sensor_status_id=helpers.sensor_status_of(session).id, updated_at=NOW))
    helpers.create_mode(session, "comfort")
    grants: dict[str, list[tuple[str, int | None]]] = {
        "admin": [(code, None) for code in (
            "zone.read", "zone.manage", "setpoint.write", "override.create",
            "override.cancel", "schedule.write", "token.self")],
        "living_reader": [("zone.read", 1)],
    }
    tokens = {}
    for label, permissions in grants.items():
        owner = helpers.user_with_permissions(session, label, permissions)
        tokens[label] = issue_token(session, owner, label, permissions, None)[1]
    session.commit()
    return tokens


REQUESTS: list[tuple[str, str, str, str, Any]] = [
    ("no_token", "none", "GET", "/api/v1/zones", None),
    ("invalid_token", "invalid", "GET", "/api/v1/zones", None),
    ("list_zones", "admin", "GET", "/api/v1/zones", None),
    ("list_zones_scoped", "living_reader", "GET", "/api/v1/zones", None),
    ("read_foreign_zone", "living_reader", "GET", "/api/v1/zones/2", None),
    ("read_missing_zone", "admin", "GET", "/api/v1/zones/99", None),
    ("zone_state_empty", "admin", "GET", "/api/v1/zones/1/state", None),
    ("zone_state", "admin", "GET", "/api/v1/zones/2/state", None),
    ("override_forbidden", "living_reader", "POST", "/api/v1/zones/1/override",
     {"temperature_c": "22.0", "duration_minutes": 60}),
    ("override_invalid", "admin", "POST", "/api/v1/zones/1/override",
     {"temperature_c": "99.0", "duration_minutes": 60}),
    ("override_two_decimals", "admin", "POST", "/api/v1/zones/1/override",
     {"temperature_c": "22.25"}),
    ("override_created", "admin", "POST", "/api/v1/zones/1/override",
     {"temperature_c": "22.0", "duration_minutes": 60}),
    ("override_cancelled", "admin", "DELETE", "/api/v1/zones/1/override", None),
    ("setpoints_forbidden", "living_reader", "PUT", "/api/v1/zones/1/setpoints",
     {"setpoints": []}),
    ("setpoints_invalid_body", "admin", "PUT", "/api/v1/zones/1/setpoints", {"bad": 1}),
    ("setpoints_written", "admin", "PUT", "/api/v1/zones/1/setpoints",
     {"setpoints": [{"mode_id": 2, "temperature_c": "21.0"}]}),
    # Mode 1 is the frost mode.
    ("setpoints_frost_zero_refused", "admin", "PUT", "/api/v1/zones/1/setpoints",
     {"setpoints": [{"mode_id": 2, "temperature_c": "20.0"},
                    {"mode_id": 1, "temperature_c": "0"}]}),
    ("setpoints_read", "admin", "GET", "/api/v1/zones/1/setpoints", None),
    ("zone_create_forbidden", "living_reader", "POST", "/api/v1/zones",
     {"name": "attic", "display_name": "Attic", "operating_mode_id": 1}),
    ("zone_create_invalid", "admin", "POST", "/api/v1/zones", {}),
    ("zone_create", "admin", "POST", "/api/v1/zones",
     {"name": "attic", "display_name": "Attic", "operating_mode_id": 1}),
    ("zone_delete", "admin", "DELETE", "/api/v1/zones/3", None),
    ("me_without_right", "living_reader", "GET", "/api/v1/me", None),
    ("me", "admin", "GET", "/api/v1/me", None),
]


def build() -> dict[str, str]:
    cases = []
    with empty_database() as url, clean_environment(url), ExitStack() as stack:
        engine = create_engine(url)
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        session = Session(engine)
        tokens = {**_seed(session), "invalid": "tctl_invalid_invalid"}
        app = create_app()
        # Freeze every `utcnow` the request path imported by name.
        for name, module in list(sys.modules.items()):
            if name.startswith("thermoctl.") and hasattr(module, "utcnow"):
                stack.enter_context(patch.object(module, "utcnow", lambda: NOW))
        client = TestClient(app)
        before = _rows(session)
        cases.append(case("initial_database", None, {"rows": before}))
        for name, who, method, path, body in REQUESTS:
            headers = {} if who == "none" else {"Authorization": f"Bearer {tokens[who]}"}
            session.commit()  # end the read transaction before the app writes
            response = client.request(method, path, headers=headers, json=body)
            after = _rows(session)
            cases.append(case(name, {"token": who, "method": method, "path": path, "body": body}, {
                "status": response.status_code,
                "body": _without_secrets(response.json() if response.content else None),
                "changed_rows": {t: rows for t, rows in after.items() if rows != before[t]},
            }))
            before = after
        session.close()
        engine.dispose()
    return case_file("api/rest.json",
                     ["thermoctl/api/routes.py", "thermoctl/api/schemas.py"], cases)
