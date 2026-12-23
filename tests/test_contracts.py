"""The committed contract fixtures must match what the Python code does today."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "contracts_generate", Path(__file__).parents[1] / "tools/contracts/generate.py"
)
assert _SPEC is not None and _SPEC.loader is not None
generate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(generate)


def _surface(name: str, text: str) -> Any:
    """What a client relies on. Full schema wording changes with library upgrades."""
    document = json.loads(text)
    if name == "documents/openapi.json":
        return {
            f"{method.upper()} {path}": [
                sorted(p["name"] for p in operation.get("parameters", [])),
                sorted(operation.get("requestBody", {}).get("content", {})),
                sorted(operation["responses"]),
            ]
            for path, item in document["paths"].items()
            for method, operation in item.items()
        }
    return {
        tool["name"]: [
            sorted(tool["inputSchema"].get("properties", {})),
            sorted(tool["inputSchema"].get("required", [])),
        ]
        for tool in document
    }


LIBRARY_GENERATED = {"documents/openapi.json", "documents/mcp_tools.json"}


@pytest.fixture(scope="module")
def generated() -> dict[str, str]:
    result: dict[str, str] = generate.build()
    return result


def test_no_missing_or_stale_fixture_files(generated: dict[str, str]) -> None:
    assert sorted(generate.committed()) == sorted(generated)


@pytest.mark.parametrize("name", sorted(generate.committed()))
def test_fixture_matches_the_code(name: str, generated: dict[str, str]) -> None:
    committed, current = generate.committed()[name], generated[name]
    if name in LIBRARY_GENERATED:
        committed, current = _surface(name, committed), _surface(name, current)
    assert committed == current, (
        f"contracts/{name} drifted; run python tools/contracts/generate.py --write"
    )
