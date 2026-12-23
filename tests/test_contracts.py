"""The committed contract fixtures must match what the Python code does today."""

import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "contracts_generate", Path(__file__).parents[1] / "tools/contracts/generate.py"
)
assert _SPEC is not None and _SPEC.loader is not None
generate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(generate)


@pytest.fixture(scope="module")
def generated() -> dict[str, str]:
    result: dict[str, str] = generate.build()
    return result


def test_no_missing_or_stale_fixture_files(generated: dict[str, str]) -> None:
    assert sorted(generate.committed()) == sorted(generated)


@pytest.mark.parametrize("name", sorted(generate.committed()))
def test_fixture_matches_the_code(name: str, generated: dict[str, str]) -> None:
    assert generate.committed()[name] == generated.get(name), (
        f"contracts/{name} drifted; run python tools/contracts/generate.py --write"
    )
