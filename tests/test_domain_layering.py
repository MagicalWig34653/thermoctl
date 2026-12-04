"""The domain does not reach back into the layers built on top of it (Entflechten L3, B8).

`thermoctl/domain/__init__.py` states the rule for the adapters; this test holds it for
every outer package, including the integrations (Meross, MQTT client, actuators) and the
background services. Read from the source with `ast`, so a function-local import counts
the same as one at the top of the file.
"""

import ast
from pathlib import Path

DOMAIN = Path(__file__).resolve().parent.parent / "thermoctl" / "domain"

FORBIDDEN = (
    "fastapi",
    "starlette",
    "thermoctl.api",
    "thermoctl.app",
    "thermoctl.cli",
    "thermoctl.datenpunkt_cli",
    "thermoctl.integrations",
    "thermoctl.mcp",
    "thermoctl.services",
    "thermoctl.setup",
    "thermoctl.web",
)

# B9: credential mechanics the domain still uses directly. `thermoctl.auth.tokens` itself
# imports `domain.authz`, so moving these is a decision of its own (Todolino subcard
# "L3b: Anmeldemechanik und Domäne entflechten (B9)"), not part of this move. The
# FastAPI-bound parts of `thermoctl.auth` (dependencies, csrf, kiosk cookie) stay forbidden.
ALLOWED_AUTH = frozenset(
    {
        "thermoctl.auth.passwords",
        "thermoctl.auth.secrets",
        "thermoctl.auth.sessions",
        "thermoctl.auth.tokens",
    }
)


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append(node.module)
    return found


def _violates(module: str) -> bool:
    if module.startswith("thermoctl.auth"):
        return module not in ALLOWED_AUTH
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
    assert not _violates("thermoctl.auth.tokens")
    assert not _violates("thermoctl.config")
    assert not _violates("thermoctl.domain.modes")
    assert not _violates("thermoctl.db.models.zone")
    assert not _violates("thermoctl.applied")
