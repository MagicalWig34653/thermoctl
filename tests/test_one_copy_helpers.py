"""Jeder dieser Helfer steht genau einmal (Karten 51DD9C34 und 6E1CCA8A).

Geprüft wird der Syntaxbaum. Das Verhalten sichern die Tests der Endpunkte und von
`services/retention.py`.
"""

import ast
from pathlib import Path

import thermoctl

PACKAGE = Path(thermoctl.__file__).parent


def _nodes(path: Path) -> list[ast.AST]:
    return list(ast.walk(ast.parse(path.read_text(encoding="utf-8"))))


def _sites(paths: list[Path], matches) -> list[str]:  # type: ignore[no-untyped-def]
    return [path.name for path in paths for node in _nodes(path) if matches(node)]


def _calls(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Call) and getattr(node.func, "id", "") == name


def test_retention_deletes_in_one_block_loop() -> None:
    """Die eine Blockschleife nach Alter, dazu die Kürzung nach Größe."""
    retention = [PACKAGE / "services" / "retention.py"]
    assert len(_sites(retention, lambda n: _calls(n, "delete"))) == 2


def test_the_web_permission_refusal_is_built_in_one_place() -> None:
    web = sorted((PACKAGE / "web").rglob("*.py"))

    def refusal(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Call)
            and getattr(node.func, "id", "") == "RoomApiError"
            and any(
                isinstance(a, ast.Constant) and a.value == "Dafür fehlt die Berechtigung."
                for a in node.args
            )
        )

    assert _sites(web, refusal) == ["ui_api_rooms.py"]
    assert len(_sites(web, lambda n: _calls(n, "require_scope"))) == 1


def test_a_decimal_becomes_text_in_one_place() -> None:
    web = sorted((PACKAGE / "web").rglob("*.py"))

    def plain_optional(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.IfExp)
            and ast.unparse(node) == "format(value, 'f') if value is not None else None"
        )

    assert len(_sites(web, plain_optional)) == 1


def _defs(name: str) -> list[str]:
    """Dateien, in denen eine Funktion dieses Namens definiert wird."""
    files = sorted(PACKAGE.rglob("*.py"))
    return [
        str(p.relative_to(PACKAGE))
        for p in files
        for n in _nodes(p)
        if isinstance(n, ast.FunctionDef) and n.name == name
    ]


def test_the_rule_and_emergency_path_have_one_copy_each() -> None:
    """Karte 06F23FFE: Regel- und Notfallweg benutzen die Domänenfassung."""
    assert _defs("running_override") == ["domain/schedule.py"]
    assert _defs("_effective_override") == []
    assert _defs("switch_state") == ["domain/statistics.py"]
    assert _defs("_switch_state") == [] and _defs("commanded_state") == []
    assert _defs("source_device_ids") == ["domain/device_assignment.py"]
    assert _defs("zone_sensor_device_ids") == []
    assert _defs("moment_taken") == ["domain/schedule.py"]
    assert _defs("_moment_taken") == [] and _defs("_slot_taken") == []


def test_a_domain_refusal_becomes_422_in_one_place() -> None:
    """Card 6002BC17."""
    assert _defs("validation_error") == ["web/ui_api_rooms.py"]
    assert _defs("invalid_input") == ["web/ui_api_rooms.py"]
    for name in ("_schedule_error", "_form_error", "_invalid"):
        assert _defs(name) == []
    # The REST adapter keeps its own `_domain_error` (it raises HTTPException).
    assert _defs("_domain_error") == ["api/routes.py"]


def test_a_stored_moment_gets_its_zone_in_one_place() -> None:
    """Card 657157CF."""
    assert set(_defs("as_utc")) == {"domain/time.py"}
    assert _defs("utc_iso") == ["domain/time.py"]
    for name in ("_aware", "_as_utc", "_iso", "_moment_utc"):
        # `shadow_run._aware` deliberately stays: it keeps an already aware value.
        assert _defs(name) == (["services/shadow_run.py"] if name == "_aware" else [])
    assert _defs("_utc") == ["web/ui_api_devices.py"]
