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
