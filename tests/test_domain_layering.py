"""The domain does not reach back into the layers built on top of it (Entflechten L3, B8).

`thermoctl/domain/__init__.py` states the rule for the adapters; this test holds it for
every outer package, including the integrations (Meross, MQTT client, actuators), the
background services and the FastAPI-bound part of `thermoctl.auth` (B9: the credential
mechanics the domain needs live in `thermoctl.domain.credentials`). Read from the source
with `ast`, so a function-local import counts the same as one at the top of the file.
"""

import ast
from pathlib import Path

import pytest

DOMAIN = Path(__file__).resolve().parent.parent / "thermoctl" / "domain"

FORBIDDEN = (
    "fastapi",
    "starlette",
    "thermoctl.api",
    "thermoctl.app",
    "thermoctl.auth",
    "thermoctl.cli",
    "thermoctl.datenpunkt_cli",
    "thermoctl.integrations",
    "thermoctl.mcp",
    "thermoctl.services",
    "thermoctl.setup",
    "thermoctl.web",
)


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    parts = path.parent.parts
    package = parts[len(parts) - 1 - parts[::-1].index("thermoctl") :]
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = list(package[: len(package) - node.level + 1]) if node.level else []
            module = ".".join(base + ([node.module] if node.module else []))
            found.append(module)
            # `from thermoctl import auth` names the package only in the alias.
            found.extend(f"{module}.{alias.name}" for alias in node.names)
    return found


def _violates(module: str) -> bool:
    return any(module == name or module.startswith(f"{name}.") for name in FORBIDDEN)


def test_domain_imports_no_outer_layer() -> None:
    violations = [
        f"{path.relative_to(DOMAIN.parent.parent)}: {module}"
        for path in sorted(DOMAIN.rglob("*.py"))
        for module in _imported_modules(path)
        if _violates(module)
    ]
    assert violations == []


def test_rule_catches_what_it_is_meant_to_catch() -> None:
    """Guards the guard: a prefix typo would otherwise let everything through."""
    assert _violates("thermoctl.integrations.meross")
    assert _violates("thermoctl.integrations.mqtt.publication")
    assert _violates("thermoctl.services.cluster")
    assert _violates("thermoctl.auth.dependencies")
    assert _violates("fastapi")
    assert _violates("thermoctl.auth.tokens")
    assert _violates("thermoctl.auth")
    assert not _violates("thermoctl.domain.credentials.tokens")
    assert not _violates("thermoctl.config")
    assert not _violates("thermoctl.domain.modes")
    assert not _violates("thermoctl.db.models.zone")
    assert not _violates("thermoctl.applied")


@pytest.mark.parametrize(
    "statement",
    [
        "from thermoctl import auth",
        "from thermoctl import audit, integrations",
        "from .. import services",
        "from ..integrations.meross import client",
        "from ...auth import csrf",
    ],
)
def test_indirect_spellings_are_seen(tmp_path: Path, statement: str) -> None:
    """A package imported by name or relatively is the same import as the dotted path."""
    depth = "credentials/" if statement.startswith("from ...") else ""
    module = tmp_path / "thermoctl" / "domain" / f"{depth}probe.py"
    module.parent.mkdir(parents=True)
    module.write_text(f"def f():\n    {statement}\n", encoding="utf-8")

    assert any(_violates(name) for name in _imported_modules(module))
