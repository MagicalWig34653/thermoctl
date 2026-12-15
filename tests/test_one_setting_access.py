"""Die Einstellungszeile (`setting`, genau eine Zeile) wird an genau einer Stelle geholt (Karte 22EC600B).

Vorher stand `session.get(Setting, 1)` über vierzig Dateien verteilt, samt gleicher Helfer in
den Adaptern. Geprüft wird der Syntaxbaum, damit Kommentare den Aufruf weiter nennen dürfen.
Was gilt, wenn die Zeile fehlt (503, Vorgabewert, Absturz), entscheidet weiter jeder Aufrufer.
"""

import ast
from pathlib import Path

from sqlalchemy.orm import Session

import thermoctl
from tests.helpers import create_settings

PACKAGE = Path(thermoctl.__file__).parent
HOME = PACKAGE / "domain" / "setting_row.py"


def _mentions_setting(node: ast.AST) -> bool:
    return any(isinstance(part, ast.Name) and part.id == "Setting" for part in ast.walk(node))


def _row_accesses(path: Path) -> list[str]:
    """`x.get(Setting, …)` und jede Abfrage, die `Setting` auswählt."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in {"get", "get_one", "select", "query"} and any(
            _mentions_setting(argument) for argument in node.args
        ):
            found.append(f"{path.relative_to(PACKAGE)}:{node.lineno} {name}")
    return found


def test_the_setting_row_is_fetched_in_one_place_only() -> None:
    assert HOME.exists(), "der eine Zugriff fehlt"
    assert _row_accesses(HOME), "der Test findet den Zugriff an seiner Heimat nicht"
    elsewhere = [
        access
        for path in sorted(PACKAGE.rglob("*.py"))
        if path != HOME
        for access in _row_accesses(path)
    ]
    assert elsewhere == []


def test_the_access_returns_nothing_before_setup_and_the_row_afterwards(session: Session) -> None:
    from thermoctl.domain.setting_row import lock_setting, read_setting

    assert read_setting(session) is None
    created = create_settings(session)
    assert read_setting(session) is created
    lock_setting(session)
