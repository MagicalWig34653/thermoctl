"""Shared serialisation for the contract generators."""

import dataclasses
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any


def plain(value: Any) -> Any:
    """Turns domain values into the JSON forms described in contracts/README.md."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=UTC)
        return aware.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, timedelta):
        return int(value.total_seconds())
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value


def case(name: str, given: Any, expected: Any) -> dict[str, Any]:
    return {"name": name, "input": plain(given), "expected": plain(expected)}


def render(document: Any) -> str:
    return json.dumps(plain(document), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def case_file(path: str, sources: list[str], cases: list[dict[str, Any]]) -> dict[str, str]:
    contract = path.removesuffix(".json")
    return {path: render({"contract": contract, "source": sources, "cases": cases})}
